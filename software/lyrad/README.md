# lyrad

Lyra's daemon. Design: [docs/lyra-software.md](../../docs/lyra-software.md).

Runs with one GPU (sGPU) or two (dGPU). `[gpus] mode = "auto"` picks from the cards present; `lyrad --gpus sgpu|dgpu check` shows or forces the mode.
