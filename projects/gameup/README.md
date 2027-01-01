# GameUp and RIFE render pipeline

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

I split long renders into smaller jobs, check the returned frames and rebuild the edit with its original audio. GameUp handles restoration and RIFE handles frame interpolation.

My contribution is the job scheduling, assembly and checks. The models and footage stay outside this repository.

## Compare restoration methods

For a public workflow that keeps the source frame rate, [try FPSSynthNetv5](../fpssynthnet/README.md). On [1,024 paired samples across five games](../fpssynthnet/REPORT.md), V5 averaged 36.978 dB RGB PSNR, V4 averaged 35.623 dB and one pass of GameUpV2 averaged 34.204 dB. Those scores measure frame restoration. Interpolation and audio sync need separate checks.

The [GameUp8 comparison](../ow-v4/GAMEUP8.md) uses 60 crops from one Overwatch edit. Keep those scores separate from the GameUpV2 results above.

## Next step

Run the assembly checks against a small synthetic clip with one missing frame.
