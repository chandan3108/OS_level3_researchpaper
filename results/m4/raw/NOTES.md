# Acquisition notes

The updated IEEE report uses the completed design-version-2 acquisition on 29 November 2026. It contains 336 scheduler trials, 96 isolated characterization windows and 5,348 CPU sampling frames. All recorded thermal states were nominal. The separate wakeup study adds 64 sleep windows and 64 scheduling timing trials.

The unprivileged IOReport 1.1.0 preflight returned zero CPU-domain energy even under known single-thread work. Those values failed a responsiveness check and are excluded. The released power signal comes from Apple powermetrics. These estimates describe the CPU domain over the measurement window and conventionally include activity from other processes.

A partial first acquisition stopped on its trial-return guard after 13 scheduling trials. An ordinary background sleep returned around 101 ms after the planned window. We kept the partial run locally and restarted all blocks with identical input seeds and ordering. The new measurement integrates the fixed 1.24-second window and records actual return time separately. No pilot values enter the reported statistics.

The source hashes in the main environment record correspond byte-for-byte to the released acquisition files. The shared Correction implementation was extracted without changing its update methods from the historical simulator. Time and date fields identify measurement intervals. System serial numbers, account details, full process lists and boot arguments are omitted.

