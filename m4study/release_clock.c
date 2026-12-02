#include <errno.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    uint64_t start_ns;
    uint64_t *due;
    uint64_t *enqueued;
    size_t count;
    size_t published;
    int error;
    int stop;
    pthread_t producer;
    pthread_mutex_t lock;
    pthread_cond_t changed;
} ReleaseQueue;

uint64_t release_clock_now(void) {
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
}

static struct timespec duration(uint64_t ns) {
    return (struct timespec){(time_t)(ns / 1000000000), (long)(ns % 1000000000)};
}

int release_sleep_until(uint64_t target) {
    for (;;) {
        uint64_t now = release_clock_now();
        if (now >= target) return 0;
        struct timespec wait = duration(target - now);
        if (nanosleep(&wait, NULL) == -1 && errno != EINTR) return errno;
    }
}

static void *produce(void *argument) {
    ReleaseQueue *queue = argument;
    int error = pthread_set_qos_class_self_np(QOS_CLASS_USER_INITIATED, 0);
    pthread_mutex_lock(&queue->lock);
    for (size_t next = 0; !error && !queue->stop && next < queue->count;) {
        uint64_t target = queue->start_ns + queue->due[next];
        pthread_mutex_unlock(&queue->lock);
        error = release_sleep_until(target);
        pthread_mutex_lock(&queue->lock);
        if (error || queue->stop) break;
        uint64_t stamp = release_clock_now();
        do {
            queue->enqueued[next++] = stamp;
        } while (next < queue->count && queue->start_ns + queue->due[next] <= stamp);
        queue->published = next;
        pthread_cond_signal(&queue->changed);
    }
    queue->error = error;
    pthread_cond_signal(&queue->changed);
    pthread_mutex_unlock(&queue->lock);
    return NULL;
}

ReleaseQueue *release_queue_open(const uint64_t *due, size_t count, uint64_t start, int *error) {
    ReleaseQueue *queue = calloc(1, sizeof(*queue));
    if (!queue) {
        *error = ENOMEM;
        return NULL;
    }
    queue->due = malloc(count * sizeof(*due));
    queue->enqueued = malloc(count * sizeof(*due));
    if (!queue->due || !queue->enqueued) {
        *error = ENOMEM;
        goto free_queue;
    }
    memcpy(queue->due, due, count * sizeof(*due));
    queue->count = count;
    queue->start_ns = start;
    *error = pthread_mutex_init(&queue->lock, NULL);
    if (*error) goto free_queue;
    *error = pthread_cond_init(&queue->changed, NULL);
    if (*error) goto destroy_lock;
    *error = pthread_create(&queue->producer, NULL, produce, queue);
    if (!*error) return queue;
    pthread_cond_destroy(&queue->changed);
destroy_lock:
    pthread_mutex_destroy(&queue->lock);
free_queue:
    free(queue->due);
    free(queue->enqueued);
    free(queue);
    return NULL;
}

// Copy the newly published suffix into its original positions in the worker's array.
int release_queue_read(ReleaseQueue *queue, size_t consumed, uint64_t *timestamps, size_t *published) {
    pthread_mutex_lock(&queue->lock);
    *published = queue->published;
    if (*published > consumed) {
        memcpy(timestamps + consumed, queue->enqueued + consumed,
               (*published - consumed) * sizeof(*timestamps));
    }
    int error = queue->error;
    pthread_mutex_unlock(&queue->lock);
    return error;
}

int release_queue_wait(ReleaseQueue *queue, size_t consumed, uint64_t until) {
    pthread_mutex_lock(&queue->lock);
    int error = 0;
    while (consumed == queue->published && !queue->error) {
        uint64_t now = release_clock_now();
        if (now >= until) break;
        struct timespec remaining = duration(until - now);
        error = pthread_cond_timedwait_relative_np(&queue->changed, &queue->lock, &remaining);
        if (error == ETIMEDOUT) {
            error = 0;
            break;
        }
        if (error) break;
    }
    if (!error) error = queue->error;
    pthread_mutex_unlock(&queue->lock);
    return error;
}

int release_queue_close(ReleaseQueue *queue) {
    pthread_mutex_lock(&queue->lock);
    queue->stop = 1;
    pthread_mutex_unlock(&queue->lock);
    pthread_join(queue->producer, NULL);
    int error = queue->error;
    pthread_cond_destroy(&queue->changed);
    pthread_mutex_destroy(&queue->lock);
    free(queue->due);
    free(queue->enqueued);
    free(queue);
    return error;
}
