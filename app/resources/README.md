# Resources

Phase 1 needs no external asset files:

- All icons are inline SVG bodies rendered and tinted at runtime by `app/ui/icons.py`.
- The theme lives in `app/ui/theme.py`.
- Translations live in `app/core/i18n.py`.

Future phases can place installer assets, fonts or help documents here and add
them to `datas` in `build.spec`.
