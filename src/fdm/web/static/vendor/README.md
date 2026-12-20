# Vendored offline viewer bundle

`fdm-three.js` is a minified IIFE bundle of:

- `three@0.187.0` (MIT, see `THREE-LICENSE.txt`)
- `GLTFLoader`, `OrbitControls`, `RoomEnvironment` from the same three.js release

It exposes `window.FdmThree` for `/viewer.js`; the web workbench never loads a
CDN or remote module at runtime.

Rebuild (development machines only):

```powershell
npm install three@0.187.0 esbuild@0.25.10
# entry.js:
# import * as THREE from 'three';
# import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
# import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
# import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
# window.FdmThree = { THREE, GLTFLoader, OrbitControls, RoomEnvironment };
npx esbuild entry.js --bundle --minify --format=iife --target=es2020 `
  --legal-comments=eof --outfile=fdm-three.js
```
