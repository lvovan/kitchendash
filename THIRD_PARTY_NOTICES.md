# Third-party components

## Turing display driver

The files under `src/kitchendash/vendor/library/lcd/` are unmodified from
[mathoudebine/turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python)
at commit `36ebc0a87729d7142bde2d3147e6fad5414bd75f`.
They are licensed GPL-3.0-or-later; copyright notices are retained in the source files.
The GPL text is included in `LICENSE`.

`vendor/library/log.py` is a KitchenDash logging bridge, not the upstream logger.
`display.py` subclasses the driver to bound handshakes and surface transport failures.
The wire protocol and image serialization remain upstream implementations.

## Fonts

DejaVu Sans Condensed regular/bold are redistributed under the Bitstream Vera/DejaVu
font license, included at `src/kitchendash/assets/FONT-LICENSE.txt`.

The application and mockups 17–18 use Nunito from
[Google Fonts](https://github.com/google/fonts/tree/main/ofl/nunito), licensed under
the SIL Open Font License 1.1 at `src/kitchendash/assets/OFL-Nunito.txt`
(also included at `mockups/assets/OFL-Nunito.txt`).

## Weather data

Weather and sunrise/sunset data: [Open-Meteo](https://open-meteo.com/),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The application displays attribution. Use of the free API is for this non-commercial
family dashboard, subject to the provider's fair-use limits.
