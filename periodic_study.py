import math
from collections import deque


class Correction:

    def __init__(self, controller, gain, history=()):
        self.controller=controller;self.gain=gain
        self.completed=self.updates=0;self.last_applied=False
        self.batch=[]
        self.window=deque((h['observed_work']/h['estimate'] for h in history),maxlen=20)
        if controller=='rolling_20' and len(self.window)!=20:
            raise ValueError('rolling baseline requires the common twenty-job history')

    def observe_completion(self, delivered, estimate, alpha, cap=2.):
        if not all(math.isfinite(v) and v>0 for v in (delivered,estimate)):
            raise ValueError('completion and estimate must be finite and positive')
        ratio=delivered/estimate;self.completed+=1;self.last_applied=False
        if self.controller=='calibrated_feedback':
            value=(1-alpha)*self.gain+alpha*ratio
        elif self.controller=='rolling_20':
            self.window.append(ratio);value=sum(self.window)/len(self.window)
        elif self.controller.startswith('periodic_'):
            self.batch.append(ratio)
            if len(self.batch)<int(self.controller.split('_')[1]):return
            value=sum(self.batch)/len(self.batch);self.batch.clear()
        else:
            raise ValueError('static correction must not receive online observations')
        self.gain=max(.5,min(cap,value)) if cap else max(.5,value)
        self.updates+=1;self.last_applied=True
