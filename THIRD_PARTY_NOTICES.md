# Third-party notices

Calliope is licensed under the MIT License (see `LICENSE`). Parts of it are
**ported from third-party projects under their own licenses**; those parts keep
their original license and attribution, and are listed here.

---

## nexu-io/opentv — Apache License 2.0

<https://github.com/nexu-io/opentv> · Copyright 2026 OpenTV Contributors
(OpenDesign).

The following Calliope files are ports of opentv source files. Each carries an
Apache-2.0 header naming the file it was ported from, and every Calliope-specific
change is marked `Calliope:` in the source.

| Calliope file | Ported from (opentv) | What changed |
| --- | --- | --- |
| `calliope-backend/src/calliope/timeline/` (`models.py`, `seed.py`, `srt.py`, `render.py`) | `shared/types.ts`, `server/media/ffmpeg.ts` (`stitchClips` and helpers), `server/media/editor-captions.ts`, `server/workflows/editor-render.ts`, `web/src/components/workbenches/videoeditor/timelineUtils.ts` (`buildInitialTimelineFromCanvas`) | TypeScript/Node rewritten in Python for FastAPI; the cut is seeded from Calliope's clips table; Calliope's loudness pass and 48 kHz audio; `softSubtitles` field |
| `calliope-backend/src/calliope/canvas_layout.py` | `shared/canvas-graph.ts` (`computeCompactAutoLayout`, `getDefaultNodeDimensions`, `getNodeDimensions`) | TypeScript rewritten in Python for the backend; integer DB node ids with flat `x`/`y` node dicts returning an id → (x, y) map; used by `POST /api/canvas/{id}/tidy` |
| `calliope-web/src/lib/canvas/` (`CanvasWorkspace.svelte`, `CanvasTopBar`, `CanvasToolRail`, `CanvasDrawers`, `NodeFrame`, `NodeActions`, `NodeParamDock`, `MultiSelectBar`, `CanvasBottomBar`, `CanvasContextMenu`, `QuickConnectMenu`, `SemanticEdge`, `FlowingConnectionLine`, `layout.ts`, `graph.svelte.ts`) | `web/src/components/canvas/*` (`CanvasWorkspace.tsx`, `nodes/NodeFrame.tsx`, `NodeActions.tsx`, `NodeParamDock.tsx`, `MultiSelectBar.tsx`, `CanvasBottomBar.tsx`, `CanvasContextMenu.tsx`, `QuickConnectMenu.tsx`, `edges/SemanticEdge.tsx`, `FlowingConnectionLine.tsx`) and `shared/canvas-graph.ts` (align / spawn / placement conventions) | Component structure, layout conventions and interaction behaviors ported to Svelte 5 — components rewritten, not copied; Calliope keeps its own workflow run/queue semantics |
| `calliope-web/src/lib/editor/timelineUtils.ts`, `types.ts`, `subtitleInk.ts` | `web/src/components/workbenches/videoeditor/timelineUtils.ts`, `shared/types.ts`, `shared/editor-subtitle.ts` | Canvas-node builders dropped; soft-subtitle mode; overlap count |
| `calliope-web/src/lib/editor/editorStore.svelte.ts`, `saveQueue.ts` | `web/src/components/workbenches/videoeditor/VideoEditorWorkbench.tsx`, `web/src/store/canvasSaves.ts` | React/zustand state ported to Svelte 5 runes; project-scoped cut |
| `calliope-web/src/lib/components/editor/` (`VideoEditorWorkbench`, `EditorTimeline`, `EditorInspector`, `EditorPreviewMonitor`, `EditorMediaBin`, `EditorSaveStatus`, `video-editor.css`) | `web/src/components/workbenches/videoeditor/*` | React components rewritten in Svelte 5; stylesheet ported verbatim behind a token bridge (design tokens and the `box-sizing` reset opentv gets from its design system) |
| `calliope-backend/src/calliope/stage/` (`models.py`, `defaults.py`, `formations.py`, `prompt_builder.py`, `migrate.py`) | `shared/types.ts` (`Stage3DState` and its friends), `web/src/components/workbenches/director3d/sceneBuilder.ts` (defaults, focal math, formations, `buildSceneFromPrompt`), `web/src/utils/stage3dActors.ts`, `Director3DWorkbench.tsx` (`makeDefaultCameras`) | Python rewrite of the stage document model, deterministic prompt builder, formations and defaults; Calliope adds the keyframe `motion` model, approval gates, absolute asset paths and the v1 Build Scene migration |
| `calliope-web/src/lib/stage/` (`types.ts`, `mannequin.ts`, `sceneBuilder.ts`, `stageActors.ts`, `viewport3d.ts`, `sampleStageTrack.ts`, `stageEngine.ts`, `stageStore.svelte.ts`, `director-desk.css`) | `shared/types.ts`, `web/src/components/workbenches/director3d/mannequin.ts`, `sceneBuilder.ts`, `Director3DViewport.tsx`, `Director3DWorkbench.tsx`, `director3d.css`, `web/src/utils/stage3dActors.ts`, `web/src/utils/viewport3d.ts` | Pure modules copied verbatim (import paths only); the React viewport becomes a plain `StageEngine` class + Svelte 5 store; Calliope adds keyframe motion tracks, the Motion tab, canvas sync and absolute asset paths; stylesheet ported verbatim behind a token bridge |
| `calliope-web/src/lib/stage/components/` (`DirectorDesk.svelte`, `StageDrawer.svelte`, `StageInspector.svelte`, `StageViewport.svelte`, `AxisInputs.svelte`) | `Director3DWorkbench.tsx`, `Director3DViewport.tsx` | React components rewritten in Svelte 5 |

Not included from opentv (and never to be added): the Sculta pipeline
(GPL-3.0 CLI), yt-dlp (GPL-3.0), and `@powerformer/*` packages (unlicensed).

### opentv NOTICE (verbatim)

```
OpenTV
Copyright 2026 OpenTV Contributors (OpenDesign)

This product is licensed under the Apache License, Version 2.0 (see LICENSE).

================================================================================
Upstream & Ecosystem Attributions
================================================================================

OpenTV includes brand badges, local-agent wall artwork, and architectural
patterns adapted from OpenDesign / OpenGame (Apache-2.0):
  - https://github.com/nexu-io/open-design
  - https://github.com/nexu-io/opengame

The signed configuration reader includes the canonical JSON serializer and
adapts the verifier and store from OpenMotion (Apache-2.0):
  - https://github.com/nexu-io/openmotion/tree/77490055247ea9da97e675603e7ab4223aaab595/packages/signed-config

================================================================================
Third-Party Dependencies Summary
================================================================================

OpenTV uses dependencies declared in package.json and desktop/package.json.
Separately licensed programs retain their own terms.

1. Direct Dependencies (Permissive Licenses):
   - Apache-2.0: typescript, puppeteer-core
   - MIT: @earendil-works/pi-coding-agent 1.10.0 (https://github.com/earendil-works/pi)
   - MIT: @hono/node-server, @modelcontextprotocol/sdk, @vitejs/plugin-react,
     @xyflow/react, concurrently, electron, electron-builder, electron-updater,
     hono, react, react-dom, zod, zustand, vite, jsonc-parser, proper-lockfile,
     toml-eslint-parser
   - BSD-3-Clause: smol-toml
   - ISC: yaml
   - Dual-Licensed (used strictly under MIT): jszip ("MIT OR GPL-3.0-or-later")
     is elected and used solely under the MIT license option.

2. Transitive Dependencies:
   Principal pi dependencies:
   - MIT: @earendil-works/pi-agent-core, @earendil-works/pi-ai,
     @earendil-works/pi-codemode, @earendil-works/pi-mcp,
     @earendil-works/pi-schema, @earendil-works/pi-telemetry,
     @earendil-works/pi-tui, @anthropic-ai/sdk, quickjs-wasi, typebox,
     marked, chalk
   - Apache-2.0: @google/genai, openai, @silvia-odwyer/photon-node
   - BSD-3-Clause: diff

   Other dependencies:
   - BlueOak-1.0.0: graceful-fs
   - Permissive licenses including MIT, ISC, Apache-2.0, BSD-2-Clause,
     BSD-3-Clause, 0BSD, CC-BY-4.0, and MIT/Zlib.

3. Proprietary account connector (desktop packages):
   - @powerformer/vela-cli 0.1.14 (UNLICENSED), provided by OpenDesign.
     The desktop package includes its platform-specific native vela executable
     for optional OpenDesign Cloud sign-in. The Apache-2.0 license for OpenTV
     does not grant rights to this executable. Local BYOK needs no sign-in.

4. Standalone media programs (desktop packages):
   - yt-dlp (standalone PyInstaller executable, GPL-3.0-or-later).
     See app-server/resolver for licenses, third-party notices and the
     source archive name accompanying this release.
   - FFmpeg and ffprobe 8.1.4 (LGPL-2.1-or-later), built with OpenH264
     2.7.0 (BSD-2-Clause) and zlib 1.4 (Zlib). For license texts, sources
     and build instructions see app-server/media in the app resources.
   - Windows media tools include MinGW-w64 winpthreads (MIT and BSD-style
     terms) and GCC runtimes (libgcc and libstdc++, GPL-3.0-or-later with
     GCC Runtime Library Exception 3.1). See app-server/media/MEDIA.txt.

Agent configuration switching adapts the live patch and transaction design of
cc-switch (https://github.com/farion1231/cc-switch).

MIT License

Copyright (c) 2025 Jason Young

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Apache License, Version 2.0 (verbatim)

```
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Work; within the Source form or documentation,
          if provided along with the Work; or within a display generated
          by the Derivative Works, if and wherever such third-party
          notices normally appear. The contents of the NOTICE file
          are for informational purposes only and do not modify the
          License. You may add Your own attribution notices within
          Derivative Works that You distribute, alongside or as an
          addendum to the NOTICE text file from the Work, provided
          that such additional notices cannot be construed as
          modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate intent or
      gross negligence) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   Copyright 2026 OpenTV Contributors

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
```
