# NeuroReadout interface assets

- `brain-mark.png`: the approved 16C brain/dendrite concept, refined from the selected Forest & Paper reference using Image Gen during design exploration. Transparent raster master, also used for the site icon. The wordmark is live Manrope type: Neuro regular, Readout bold. Source reference is retained in the local ignored design workspace.
- `fonts/`: Manrope from `@fontsource/manrope` 5.3.0. WOFF2 subsets cover the scripts in that package and weights 400–800. License: `fonts/OFL.txt`. Loaded from the same origin; no font service requests.
- `icons/`: regular Phosphor icons exported from `@phosphor-icons/react` 2.1.10 into static SVG files. License: `icons/LICENSE`. They are library assets, not a runtime React dependency. CSS masks and image elements consume these files.
- `social-card.png`: a 1200 × 630 browser rendering of the same logo, bundled type and palette. Regenerate with `python tools/build_social_card.py` in the development environment with Playwright and Chrome available.

The runtime has no dependency on the ignored atlas folder, its node_modules or its demo data. Palette tokens live in `styles.css`. Custom topic colors remain data-driven; labels use a tint against the active surface and the theme text color, with a contrast-calculated solid fallback.
