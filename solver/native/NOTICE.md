# Native cross-cone search: source and method attribution

## Reused exact DAG utilities and shallow synthesis

`crosscone/dag_kernel.hpp` and `crosscone/local_synth.hpp` were extracted from
`cpp/reverse_trunk_lns_flat.cpp` in John Taylor's public
[Santa 2026 GPU-IO dataset, version 110](https://www.kaggle.com/datasets/johntaylorai/santa-2026-gpu-io/versions/110).
The dataset catalog labels this source distribution **CC0: Public Domain**.
The original comments and attribution are preserved in the extracted files.

- Explicit download: `https://www.kaggle.com/api/v1/datasets/download/johntaylorai/santa-2026-gpu-io?datasetVersionNumber=110`
- Archive SHA-256: `38531e2912495fbdfdd406331e9027e923b2b2ae289daaaa3c8e533cfcd7fe13`
- Original complete source SHA-256: `a00e111c3334668e0fee78896236b865ea0c2dac0fbf0305145b19894e95790f`

The extracted utilities implement exact bounded arithmetic, value DAGs,
register scheduling and emission, register rescue, and shallow cone synthesis.
The full downloaded optimizer and its competition data are not vendored here.

## Method references for the new implementation

The hot-helper Horner query in `crosscone/hot_horner.hpp` is an independent
exact-path implementation of the idea described in Xinzex's
[Cross-Cone Cascade notebook](https://www.kaggle.com/code/xinzex/santa-2026-cross-cone-cascade-lb-125-061).
The primary notebook source and archived source agreed after line-ending
normalization. Its historical 218-to-217 result on `scored_0799` was reproduced
from the public archived parent. The known output program is not embedded in
this implementation.

The bounded CPU index in `d2/d2_repair.hpp` is an independent implementation
informed by the repair families in Nagendra Adisesha's
[GPU Depth-2 Lateral Rebuild notebook](https://www.kaggle.com/code/nagendraadisesha/santa-2026-gpu-d2-lateral-rebuild-lb-125-190).
No CUDA kernel, Bloom filter, or upstream Triwalk implementation is copied into
this index. The indexed universe is bounded and differs from the GPU search.

`crosscone/crosscone.cpp` and `crosscone/global_closure.hpp` contain the new
orchestration, target-grounded whole-program recipe reconstruction, neutral
state selection, and measured integration of these components. Source hashes
for the actual files used in a run are recorded in its manifest.

The separately vendored Apache-2.0 Triwalk engine remains under its existing
[license and notice](../third_party/goodpjw2008/NOTICE.md). A public archive's
catalog label does not change upstream license terms.
