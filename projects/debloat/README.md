# CandlestickDebloat · Serpentine FPS Guide

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public source**

I made a [PowerShell launcher](https://github.com/yandleyick/CandlestickDebloat/blob/main/install.ps1) for the **35 settings** I selected in Chris Titus Tech’s WinUtil 26.11.13 and the steps I use to prepare a GeForce driver with TechPowerUp’s NVCleanstall 1.19.0.

[Read the guide](https://github.com/yandleyick/CandlestickDebloat/blob/main/Serpentine-FPS-Guide.pdf) · [Review the preset](https://github.com/yandleyick/CandlestickDebloat/blob/main/winutil.json) · [Inspect the driver helper](https://github.com/yandleyick/CandlestickDebloat/blob/main/nvidia.ps1)

## Preview the settings

[Download the repository ZIP](https://github.com/yandleyick/CandlestickDebloat/archive/refs/heads/main.zip) and extract it. Open PowerShell in the folder containing `install.ps1`. The preview prints the selections and exits before downloading tools or changing your PC.

```powershell
.\install.ps1 -Preview
```

Read the [effects of the Windows preset](https://github.com/yandleyick/CandlestickDebloat#before-applying-the-windows-preset) before applying anything. The list includes removing OneDrive and Edge, disabling search indexing and turning off BitLocker. The clean driver install resets NVIDIA profiles.

## Measure the result

Choose a replay or benchmark you can run twice. Record your resolution, graphics settings, average FPS and 1% lows. If you choose to make changes, repeat the same test and compare the results on your PC.
