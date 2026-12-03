# Local Three.js runtime

`three-r125.min.js` is the unmodified r125 browser build used by the supplied Stitch
ANIMATION_8 snippet. Source: https://raw.githubusercontent.com/mrdoob/three.js/r125/build/three.min.js

SHA-256: `714548a9746ceb2a35621cce2e0c89fe3d8f1d698fbd1db9a87c18c17f6d7327`

License: MIT; retained in `three-LICENSE.txt` from
https://raw.githubusercontent.com/mrdoob/three.js/r125/LICENSE.

Load `three-runtime.js` immediately before the library. r125's bundled generator
runtime tries a strict-mode assignment to `regeneratorRuntime` and, if that fails,
uses `Function(...)`. Predeclaring the variable allows the first assignment and
avoids the eval fallback under Maximus's unchanged `script-src 'self'` policy.

Only the local scripts are served. There are no runtime CDN requests, loaders,
external models/textures, or additional Python/npm application dependencies.
