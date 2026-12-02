# Data Hall vendor files

Third-party files the Data Hall page (`docs/hall/index.html`) loads from the site itself, so the page makes no outside requests. Each is copied byte for byte from the official npm package named below, fetched from registry.npmjs.org at the pinned version and checked against the sha512 integrity the registry publishes. `scripts/vendor_hall.py` writes them and this file; `--check` fetches the packages again and compares. Nothing here is changed from the package.

## three 0.128.0

three.js r128. License: MIT, in the `LICENSE` file beside the files.

- Tarball: https://registry.npmjs.org/three/-/three-0.128.0.tgz
- Integrity: `sha512-i0ap/E+OaSfzw7bD1TtYnPo3VEplkl70WX5fZqZnfZsE3k3aSFudqrrC9ldFZfYFkn1zwDmBcdGfiIm/hnbyZA==`

| File | From the package | sha256 |
|---|---|---|
| `three/LICENSE` | `LICENSE` | `7dddf7c5b8fd10ee654db8857d75d104b5557889aa5a91fc4ca545ea7c07062f` |
| `three/build/three.min.js` | `build/three.min.js` | `9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2` |
| `three/examples/js/controls/OrbitControls.js` | `examples/js/controls/OrbitControls.js` | `02bb4ade710f3e607329e37a21f098bc3ac70eb6e33daf8a65e79f4db785e7b2` |
| `three/examples/js/objects/Reflector.js` | `examples/js/objects/Reflector.js` | `a8db19d9af1a91c07f9da9620600ce1dbf4e18299edad6da8d51f5d1188effb8` |
| `three/examples/js/shaders/CopyShader.js` | `examples/js/shaders/CopyShader.js` | `6b5da4fe3b410286974590885f82fe4a446f25c728f7d6c888e2a2a331333949` |
| `three/examples/js/shaders/LuminosityHighPassShader.js` | `examples/js/shaders/LuminosityHighPassShader.js` | `00ed0682e61ca207d9c62298269472d6d4eedd9d33528400e7cbc633da8544da` |
| `three/examples/js/postprocessing/EffectComposer.js` | `examples/js/postprocessing/EffectComposer.js` | `4fc320fa3185847797332bc2b0125b1a39b9cf5fc4170a2f180cfa54fb057a2b` |
| `three/examples/js/postprocessing/RenderPass.js` | `examples/js/postprocessing/RenderPass.js` | `57a549b2d6a947cddf0385a804dc70c3b2d155663d908e99e35d42274b3878be` |
| `three/examples/js/postprocessing/ShaderPass.js` | `examples/js/postprocessing/ShaderPass.js` | `2e64890b8e4c4dafcfd796d5c84877f2ad36a101c83263211c500ec40eaf1240` |
| `three/examples/js/postprocessing/UnrealBloomPass.js` | `examples/js/postprocessing/UnrealBloomPass.js` | `1ed342b273e9b077a3e92e5caeecd45043f03071306c696564d5b53f0562dced` |

## @fontsource/barlow-condensed 5.3.0

Barlow Condensed 500 and 600, latin, woff2. License: OFL-1.1, in the `LICENSE` file beside the files.

- Tarball: https://registry.npmjs.org/@fontsource/barlow-condensed/-/barlow-condensed-5.3.0.tgz
- Integrity: `sha512-RA7MmIx0v3eQ6Gcf74qLVLOwLB0GpPOzx+eU9iG/AmCnSJGcIWYeU8y6CEMGZ210MGwGg5CZhzLkkvyZdTTk1g==`

| File | From the package | sha256 |
|---|---|---|
| `fonts/barlow-condensed/LICENSE` | `LICENSE` | `046ee27d8bddc6b6ee08eee53c96dbf3ec1f6df561644e018507dd8ffcb11d31` |
| `fonts/barlow-condensed/barlow-condensed-latin-500-normal.woff2` | `files/barlow-condensed-latin-500-normal.woff2` | `460f141ec8f6c9a1516bfd2bd9fe71656246d7a9d04a0955faf53158d8970c4c` |
| `fonts/barlow-condensed/barlow-condensed-latin-600-normal.woff2` | `files/barlow-condensed-latin-600-normal.woff2` | `215a93c696f442034a46fbb382958f753fda60e30490683aeea6b235fcbb2b66` |

## @fontsource/ibm-plex-sans 5.3.0

IBM Plex Sans 400, 500 and 600, latin, woff2. License: OFL-1.1, in the `LICENSE` file beside the files.

- Tarball: https://registry.npmjs.org/@fontsource/ibm-plex-sans/-/ibm-plex-sans-5.3.0.tgz
- Integrity: `sha512-CbE4CbbEEZJX860XyUiRpsksXIQR8Rp2XDva2VO53NJox9tVNtusrysd2x5YkUEY3ErQ66W1IiiQL8/wihhw5w==`

| File | From the package | sha256 |
|---|---|---|
| `fonts/ibm-plex-sans/LICENSE` | `LICENSE` | `d0283623ef57e722fd0eb688a8041589670c608ab780cd3612d06ba6f153d3fd` |
| `fonts/ibm-plex-sans/ibm-plex-sans-latin-400-normal.woff2` | `files/ibm-plex-sans-latin-400-normal.woff2` | `3b646991d30055a93a4ecc499713d4347953a74a947ecab435ab72070cbdab0e` |
| `fonts/ibm-plex-sans/ibm-plex-sans-latin-500-normal.woff2` | `files/ibm-plex-sans-latin-500-normal.woff2` | `0717336fb31fcdcde4b8deb3675bb4a0f7f6d484864afcd6751ac29975962203` |
| `fonts/ibm-plex-sans/ibm-plex-sans-latin-600-normal.woff2` | `files/ibm-plex-sans-latin-600-normal.woff2` | `8960851d691c054ed38e259bdcf1a6190d157b4203ed5bb32c632a863fb8ec2f` |
