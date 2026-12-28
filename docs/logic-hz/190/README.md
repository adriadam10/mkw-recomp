# docs/logic-hz/190

The batches of sites of version 1.9.0 to read, and the readings sent so far. How to read one and send it:
[../README.md](../README.md).

- `*.in.tsv`: a batch's sites (`site form function value field census`).
- `*.<login>.tsv`: a reading of that batch by a GitHub user; `maintainers` is ours (made with AI agents, checked
  against the binary with `frames_merge.py` before merging).

The table is generated (`uv run cog -r -I tools/analisis/bin docs/logic-hz/190/README.md`); **open** means nobody has
sent a reading yet.

<!-- [[[cog import frames_batches; frames_batches.emit(cog, "190") ]]] -->
45 of 45 batches read, 0 sites open.

| Batch | Form | Its functions run | Sites | Read by |
|---|---|---|---|---|
| [b1](b1.in.tsv) | count/lerp/tick | every step | 58 | [maintainers](b1.maintainers.tsv) |
| [b2](b2.in.tsv) | lerp/tick | every step | 63 | [maintainers](b2.maintainers.tsv) |
| [b3](b3.in.tsv) | count/lerp/tick | every step | 45 | [maintainers](b3.maintainers.tsv) |
| [b4](b4.in.tsv) | lerp/tick | every step | 36 | [maintainers](b4.maintainers.tsv) |
| [b5](b5.in.tsv) | lerp/tick | every step | 35 | [maintainers](b5.maintainers.tsv) |
| [c1](c1.in.tsv) | count/lerp/tick | not every step | 36 | [maintainers](c1.maintainers.tsv) |
| [c2](c2.in.tsv) | count/lerp/tick | not every step | 34 | [maintainers](c2.maintainers.tsv) |
| [c3](c3.in.tsv) | count/lerp/tick | not every step | 39 | [maintainers](c3.maintainers.tsv) |
| [c4](c4.in.tsv) | lerp/tick | not every step | 32 | [maintainers](c4.maintainers.tsv) |
| [c5](c5.in.tsv) | count/lerp/tick | not every step | 34 | [maintainers](c5.maintainers.tsv) |
| [c6](c6.in.tsv) | lerp/tick | not every step | 34 | [maintainers](c6.maintainers.tsv) |
| [c7](c7.in.tsv) | lerp/tick | not every step | 29 | [maintainers](c7.maintainers.tsv) |
| [c8](c8.in.tsv) | lerp/tick | not every step | 32 | [maintainers](c8.maintainers.tsv) |
| [c9](c9.in.tsv) | lerp/tick | not every step | 31 | [maintainers](c9.maintainers.tsv) |
| [c10](c10.in.tsv) | count/lerp/tick | not every step | 33 | [maintainers](c10.maintainers.tsv) |
| [c11](c11.in.tsv) | lerp/tick | not every step | 28 | [maintainers](c11.maintainers.tsv) |
| [d01](d01.in.tsv) | count | every step | 75 | [maintainers](d01.maintainers.tsv) |
| [d02](d02.in.tsv) | count | every step | 117 | [maintainers](d02.maintainers.tsv) |
| [d03](d03.in.tsv) | count | every step | 61 | [maintainers](d03.maintainers.tsv) |
| [d04](d04.in.tsv) | count | every step | 72 | [maintainers](d04.maintainers.tsv) |
| [d05](d05.in.tsv) | count | every step | 108 | [maintainers](d05.maintainers.tsv) |
| [d06](d06.in.tsv) | count | every step | 72 | [maintainers](d06.maintainers.tsv) |
| [d07](d07.in.tsv) | count | every step | 105 | [v4l3r10](d07.v4l3r10.tsv) |
| [d08](d08.in.tsv) | count | every step | 104 | [v4l3r10](d08.v4l3r10.tsv) |
| [d09](d09.in.tsv) | count | every step | 71 | [v4l3r10](d09.v4l3r10.tsv) |
| [d10](d10.in.tsv) | count | every step | 96 | [v4l3r10](d10.v4l3r10.tsv) |
| [d11](d11.in.tsv) | count | every step | 77 | [v4l3r10](d11.v4l3r10.tsv) |
| [d12](d12.in.tsv) | count | every step | 80 | [v4l3r10](d12.v4l3r10.tsv) |
| [d13](d13.in.tsv) | count | every step | 83 | [v4l3r10](d13.v4l3r10.tsv) |
| [d14](d14.in.tsv) | count | every step | 72 | [v4l3r10](d14.v4l3r10.tsv) |
| [d15](d15.in.tsv) | count | every step | 132 | [v4l3r10](d15.v4l3r10.tsv) |
| [d16](d16.in.tsv) | count | every step | 117 | [v4l3r10](d16.v4l3r10.tsv) |
| [d17](d17.in.tsv) | count | every step | 50 | [v4l3r10](d17.v4l3r10.tsv) |
| [d18](d18.in.tsv) | count | every step | 77 | [v4l3r10](d18.v4l3r10.tsv) |
| [d19](d19.in.tsv) | count | every step | 59 | [v4l3r10](d19.v4l3r10.tsv) |
| [d20](d20.in.tsv) | count | every step | 32 | [louisdibiasi](d20.louisdibiasi.tsv) |
| [e1](e1.in.tsv) | countdown | every step | 36 | [maintainers](e1.maintainers.tsv) |
| [e2a](e2a.in.tsv) | countdown | not every step | 28 | [v4l3r10](e2a.v4l3r10.tsv) |
| [e2b](e2b.in.tsv) | countdown | not every step | 26 | [v4l3r10](e2b.v4l3r10.tsv) |
| [e2c](e2c.in.tsv) | countdown | not every step | 25 | [v4l3r10](e2c.v4l3r10.tsv) |
| [e2d](e2d.in.tsv) | countdown | not every step | 102 | [v4l3r10](e2d.v4l3r10.tsv) |
| [e2e](e2e.in.tsv) | countdown | not every step | 80 | [v4l3r10](e2e.v4l3r10.tsv) |
| [e2f](e2f.in.tsv) | countdown | not every step | 22 | [v4l3r10](e2f.v4l3r10.tsv) |
| [e3](e3.in.tsv) | countdown | every step | 5 | [v4l3r10](e3.v4l3r10.tsv) |
| [e4](e4.in.tsv) | countdown | not every step | 33 | [v4l3r10](e4.v4l3r10.tsv) |
<!-- [[[end]]] -->
