# goodpjw2008 value-set annealer

`triwalk.cpp` is vendored byte-for-byte from the dataset archive member `triwalk.cpp`. The original attribution supplied with the reviewed public source follows.

## Original attribution

triwalk.cpp is goodpjw2008's value-set annealer for Santa 2026, copied unchanged from the Kaggle dataset
"Santa 2026 DAG-LNS programs" (https://www.kaggle.com/datasets/goodpjw2008/santa-2026-dag-lns-programs, version of
2026-11-25), published under the Apache License 2.0. All credit for the engine belongs to the original author; their
notebook "Santa 2026 | Fresh-Program Re-Search" describes it and measures it.
Build: g++ -O3 -std=c++17 triwalk.cpp -o triwalk. Our driver is search/runner.py (strategy "triwalk"); the run options
(--cap/--T/--rb/--deep sets) are the defaults of the author's tri_driver.py.


## Repository integration

The repository wrapper is `solver/value_set_search.py`. It validates inputs and engine output, preserves checkpoints and equal-length variants, and collects complete submissions. Build products and run data are generated only inside the chosen, ignored run directory.

The Apache License 2.0 is reproduced in `LICENSE`; the official text is available at https://www.apache.org/licenses/LICENSE-2.0.txt . No changes have been made to the vendored C++ source.

Vendored source SHA256: `e9d8ac4e95dfa35dfb87d61662ca927e81a0da5713dd78880eeb7f9b50781dc6`.
