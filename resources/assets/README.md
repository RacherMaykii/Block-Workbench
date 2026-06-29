# Block Workbench - Game Assets

This directory contains Minecraft Bedrock resource data used by Block Workbench at runtime.
It is organised so future versions can add versioned asset folders without changing code paths.

## Structure

```text
assets/
├── README.md
└── vanilla/                       # Vanilla Minecraft Bedrock data
    ├── terrain_texture.json       # Block -> texture mapping
    ├── item_texture.json          # Item -> texture mapping
    └── textures/
        ├── blocks/                # Block texture PNG/TGA files
        ├── items/                 # Item texture PNG/TGA files
        ├── environment/           # Environmental textures
        ├── colormap/              # Biome tint color maps
        ├── entity/                # Entity textures used by some item icons
        └── misc/                  # Miscellaneous textures
```

## Usage

Python code references this directory through `core.constants.VANILLA_ASSETS`.

## Source and license notes

The current vanilla data was extracted from the Minecraft Bedrock sample resource pack used during development.
Before public distribution, confirm that every bundled asset is allowed for your intended release model and keep the relevant notices with the release.
