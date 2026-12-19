# OW-Synth V4 Ultra 25M weights

© 2026 yandleyick. The trained parameters in this directory, their reassembled PyTorch checkpoint and their ONNX export are released under [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-nc-sa/4.0/) ([legal code](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en)). This is a noncommercial release. The separate [MIT license](../LICENSE) covers the V4 source code and documentation.

## Attribution and changes

OW-Synth V4 Ultra 25M by [yandleyick](https://github.com/yandleyick/jUjU-software/tree/main/projects/ow-v4) is a separately trained five-frame student. Its training mix included outputs from the OW-Synth v3-HD pipeline, which uses [2× GameUpV2-TSCUNet by Kim2091](https://openmodeldb.info/models/2x-GameUpV2-TSCUNet) under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). V4 uses its own architecture, loss functions, training run and learned parameters. The ONNX file converts the selected V4 EMA checkpoint to a graph with FP16 internals. Neither the teacher models nor their training examples are included.

Keep attribution and license links with redistributed copies, identify changes and share adaptations under the same license. No endorsement by the teacher model's creator is implied. No warranty is provided.

## Original files

Run `python weights.py` from the project directory to assemble and verify both files.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `owvsr_v4_ultra_25m_best_ema.pth` | 51,301,531 | `5a3e9b2d3e75ec5188880fe95674ed384001dce374d29219306095c82c1d9bb0` |
| `OWVSR_v4_Ultra_25M_fp16.onnx` | 51,642,475 | `602719f3f7e1bed7e7d6df3d8138eec25c9f6a190ccce350948641e8e2542ebc` |
