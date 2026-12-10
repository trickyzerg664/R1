# Teacher recovery pilot

- 2026-12-10T21:52:52+08:00 Prepared 32 frozen failures in /root/data/search-r1/sft-runs/teacher-recovery-pilot-20261210-v1. Up to 32 locator and 48 teacher calls. The original lzy container resumed CUDA access and passed an FP16 test. Isolated loopback API tested role separation and usage parsing. Two fixed-response fixtures completed 4 replay arms with real Wiki18 and step 88. Verified one effective search followed by an incorrect student answer and one grounded direct answer, and exported two distinct fixture supervision rows. No live API requests. Teacher endpoint and model configuration pending. Fixture outputs are in /root/data/search-r1/sft-runs/teacher-recovery-smoke-20261210-v1.

See [run instructions](../TEACHER_RECOVERY_PILOT.md).
