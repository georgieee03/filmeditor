# Clip FX and keyframes (inspector)

Added 2026-10-16/17. The features follow ArtCraft's OpenCut-based video editor and are built
only from operations the installed Shotcut MCP engine already supports (`add_filter`,
`update_filter`, `remove_filter`, `move_filter` and `animate_clip`) plus MLT services that
`melt -query` lists on this Mac. Every action is a single revision-checked `edit()` batch, so
locked tracks and undo history apply as they do for other edits.

## Keyframes

- **What it does.** *Keyframe at playhead* adds or replaces a point for the ticked channels
  (Motion, Opacity, Volume), using the values in Motion & audio. You can delete individual
  points and jump to them.
- **Easing.** Choose Linear, Hold (MLT discrete) or Smooth (MLT spline). Smooth is approximate
  between points. One easing applies to all channels.
- **Whole-clip ramp.** This replaces the ticked channels with a single start-to-end ramp.
- **How it works.** Each batch sends one `animate_clip` call, in which every channel has a
  value at every point.
- **When a channel can't be read.** The engine snapshot does not expose the frame offsets of
  an animation filter. Clip FX therefore stamps the filters it animates with
  `film:clipfx-keys` (the clip's in-point plus a signature). In these cases it reports the
  channel as unreadable and offers a whole-clip ramp, rather than guessing:
  - trims;
  - right-hand split halves;
  - animation written by the chat agent or the engine directly.

## Clip FX

| Effect | MLT services | Notes |
| --- | --- | --- |
| Shape mask: Cutout | `mask_start` + `frei0r.alphaspot` | Rectangle or ellipse, with centre, size, feather and invert. Cuts out only over a lower video track. |
| Shape mask: Masked blur | `mask_start` → `avfilter.gblur` → `mask_apply` | Blurs inside or outside the shape. |
| Blend mode | `qtblend_mode` (`mode` = QPainter::CompositionMode integer) | Only affects clips on upper video tracks; the bottom track is not composited. |
| Blur | `avfilter.gblur` (`av.sigma`) | Static. |
| Cinematic bars | `mask_start` → `brightness` level 0 → `mask_apply` | Choose 2.39:1, 2.0:1 or 1.85:1, computed from the sequence size. Solid black on any track. |

Filters that Clip FX creates carry `film:clipfx`, `film:clipfx-group` and `film:clipfx-role`.
*Remove* deletes exactly that group. If one member of a group is deleted from Applied effects,
the group shows "Needs repair".

## Evidence and limits

These results come from synthetic media and a scratch project, not a native acceptance run.
- **Engine checks:** `tests/real_clipfx_acceptance.py` (run manually; it builds payloads with
  the real `web/clipfx.js` through `tests/clipfx_payloads.js`) passed 102/102 checks against a
  throwaway project with `testsrc2`/`smptebars` clips. It uses `plan_project_edit`,
  `edit_project` and read-back, and covers trims, splits, locked tracks and removals.
- **UI checks:** 27 checks of the real `index.html` passed in headless Chromium, with the API
  stubbed. That script was a one-off in the implementer's scratch directory and is not in the
  repository.
- **alphaspot parameters:** semantics (half-size, min/max alpha, operation) were measured on
  the installed plugin through in-memory buffers. The bar geometry is pixel-exact for the
  tested sizes.
- **Not yet verified:**
  - the rendered look of masks, bars and blend modes in a real export;
  - behaviour in the native WKWebView app.
- **Engine limits:**
  - extending a trimmed clip leaves its animation range at the old length until it is
    re-animated;
  - clips that share one source service are edited together, and the UI warns about this.
