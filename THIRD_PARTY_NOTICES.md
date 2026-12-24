# Third-party software

Stockflow is under the [Apache License 2.0](LICENSE). Its dependencies are installed by uv and npm under their own
licences; the exact versions are in `uv.lock` and `apps/frontend/package-lock.json`. Most use MIT, BSD, ISC or
Apache-2.0. This page names the others and what our output contains. It is a summary, not legal advice.

## Dependencies with other terms

| Software | Licence | Where |
|---|---|---|
| libvips, through `sharp` (a dependency of Next.js) | LGPL-3.0-or-later | Server of the frontend, as a separate library |
| certifi, pathspec | MPL-2.0 | Python environment |
| lightningcss, axe-core | MPL-2.0 | Building and checking the frontend |
| Archivo, Spline Sans Mono | SIL Open Font License 1.1 | Fonts served by the frontend |
| caniuse-lite | CC-BY-4.0 | Data, a dependency of Next.js |
| Matplotlib | Matplotlib licence, similar to that of Python | Charts |

Pandoc (GPL-2.0-or-later) and TeX Live (several free licences) are separate programs that Stockflow starts when they are
installed. The API image contains them, from Debian.

## Files that Stockflow writes

| File | Contains |
|---|---|
| `report.html` and charts as HTML | [Plotly.js](https://github.com/plotly/plotly.js) (MIT), with its notice |
| Reports as PDF | Parts of the fonts DejaVu and Latin Modern, whose licences allow it |
| Standalone model pages and stories | The model and JavaScript of Stockflow (Apache-2.0) |
| Programs in Python, Julia, MATLAB, R and JavaScript | The model and small helper functions of Stockflow (Apache-2.0) |

Your models, data and results are yours: the licence of Stockflow does not extend to them.

## Before you publish images

A container image distributes everything inside it, including the operating system packages. Whoever publishes images
must include the licences of their contents, among them the LGPL for libvips and
the GPL for Pandoc, with its offer of source code. This project publishes no images. The Dockerfiles
copy the licence and the notices of Stockflow to `/app`; the rest is up to the publisher.
