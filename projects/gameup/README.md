# GameUp and RIFE render pipeline

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

I split long renders into smaller jobs, check the returned frames and rebuild the edit with its original audio. GameUp handles restoration and RIFE handles frame interpolation.

My contribution is the job scheduling, assembly and checks. The models and footage stay outside this repository.

## Next step

Run the assembly checks against a small synthetic clip with one missing frame.
