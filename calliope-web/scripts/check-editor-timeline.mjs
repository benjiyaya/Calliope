#!/usr/bin/env node
/**
 * Regression guard for the video editor's timeline core and autosave queue.
 *
 * `src/lib/editor/timelineUtils.ts` is opentv's timeline math ported verbatim
 * (Apache-2.0); these checks are the Calliope port of opentv's
 * `tests/workbenches-timeline.test.ts` cases plus the Calliope-specific
 * additions (soft subtitles, the seeded-chain reconciler, overlaps).
 *
 * The helpers are bundled with esbuild so the TypeScript under test is the
 * code the app ships.
 *
 * Run with `npm test` (or `node scripts/check-editor-timeline.mjs`).
 */
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const LIB = join(HERE, "..", "src", "lib", "editor");

async function load(name) {
  const out = await build({
    entryPoints: [join(LIB, `${name}.ts`)],
    bundle: true,
    format: "esm",
    platform: "node",
    write: false,
  });
  const file = join(
    mkdtempSync(join(tmpdir(), `editor-${name}-`)),
    `${name}.mjs`,
  );
  writeFileSync(file, out.outputFiles[0].text);
  return import(pathToFileURL(file).href);
}

const U = await load("timelineUtils");
const { createSaveQueue } = await load("saveQueue");

let failures = 0;
async function check(name, fn) {
  try {
    await fn();
    console.log(`  ok   ${name}`);
  } catch (err) {
    failures++;
    console.error(
      `  FAIL ${name}\n       ${String(err.message).split("\n").join("\n       ")}`,
    );
  }
}

const clip = (over = {}) => ({
  id: "c1",
  label: "Clip",
  track: "video",
  assetPath: "a.mp4",
  kind: "video",
  startSec: 0,
  durationSec: 5,
  trimStartSec: 0,
  trimEndSec: 5,
  speed: 1,
  volume: 1,
  muted: false,
  brightness: 0,
  contrast: 1,
  saturation: 1,
  filterPreset: "none",
  transitionIn: "none",
  transitionDurationSec: 0.5,
  ...over,
});
const doc = (over = {}) => ({
  aspectRatio: "16:9",
  fps: 24,
  resolution: "1080p",
  clips: [],
  subtitles: [],
  ...over,
});
const near = (a, b, eps = 1e-6) => Math.abs(a - b) < eps;

console.log("numbers");
await check("roundSec rounds to milliseconds; clampNum guards NaN", () => {
  assert.equal(U.roundSec(1.23456), 1.235);
  assert.equal(U.roundSec(Number.NaN), 0);
  assert.equal(U.clampNum(Number.NaN, 1, 3), 1);
  assert.equal(U.clampNum(9, 1, 3), 3);
});

console.log("media routing");
await check("a track filter accepts only matching media kinds", () => {
  assert.equal(U.matchesMediaTarget("video", null), true);
  assert.equal(U.matchesMediaTarget("audio", null), true);
  assert.equal(U.matchesMediaTarget("video", "video"), true);
  assert.equal(U.matchesMediaTarget("image", "video"), true);
  assert.equal(U.matchesMediaTarget("audio", "video"), false);
  assert.equal(U.matchesMediaTarget("video", "audio-vo"), false);
  assert.equal(U.matchesMediaTarget("audio", "audio-bgm"), true);
});
await check(
  "audio lands on the requested lane, else by role hint, else A1",
  () => {
    assert.equal(U.resolveMediaTrack({ kind: "video" }, "audio-vo"), "video");
    assert.equal(
      U.resolveMediaTrack({ kind: "audio" }, "audio-vo"),
      "audio-vo",
    );
    assert.equal(
      U.resolveMediaTrack({ kind: "audio", role: "sfx" }, null),
      "audio-sfx",
    );
    assert.equal(
      U.resolveMediaTrack(
        { kind: "audio", role: "bgm" },
        "audio-vo",
        "audio-bgm",
      ),
      "audio-vo",
    );
    assert.equal(
      U.resolveMediaTrack({ kind: "audio" }, "audio-bgm"),
      "audio-bgm",
    );
    assert.equal(U.resolveMediaTrack({ kind: "audio" }, null), "audio-vo");
  },
);
await check("BGM and SFX share the A2 lane when appending", () => {
  const clips = [
    clip({ id: "v", track: "video", startSec: 0, durationSec: 5 }),
    clip({
      id: "b",
      track: "audio-bgm",
      kind: "audio",
      startSec: 0,
      durationSec: 9,
    }),
    clip({
      id: "s",
      track: "audio-sfx",
      kind: "audio",
      startSec: 9,
      durationSec: 2,
    }),
  ];
  assert.equal(U.trackEndSec(clips, "audio-bgm"), 11);
  assert.equal(U.trackEndSec(clips, "audio-sfx"), 11);
  assert.equal(U.trackEndSec(clips, "audio-vo"), 0);
  assert.equal(U.trackEndSec(clips, "video"), 5);
});
await check("new clips get lane-appropriate defaults", () => {
  const bgm = U.newTimelineClip({
    id: "n",
    label: "BGM",
    kind: "audio",
    assetPath: "b.mp3",
    track: "audio-bgm",
    startSec: 3,
    durationSec: 4.004,
  });
  assert.equal(bgm.volume, 0.25);
  assert.equal(bgm.durationSec, 4.004);
  assert.equal(bgm.trimEndSec, 4.004);
  assert.equal(bgm.transitionIn, undefined);
  const vid = U.newTimelineClip({
    id: "v",
    label: "V",
    kind: "video",
    assetPath: "v.mp4",
    track: "video",
    startSec: 0,
    durationSec: 5,
  });
  assert.equal(vid.volume, 1);
  assert.equal(vid.transitionIn, "none");
  assert.equal(vid.transitionDurationSec, 0.5);
});

console.log("duration reconciliation");
await check("an untouched 5 s placeholder adopts the probed length", () => {
  const next = U.applySourceDuration(clip(), 8.02);
  assert.equal(next.sourceDurationSec, 8.02);
  assert.equal(next.durationSec, 8.02);
  assert.equal(next.trimEndSec, 8.02);
});
await check(
  "a trimmed clip keeps its trim and only learns its source length",
  () => {
    const trimmed = clip({ durationSec: 3, trimStartSec: 1, trimEndSec: 4 });
    const next = U.applySourceDuration(trimmed, 8.02);
    assert.equal(next.durationSec, 3);
    assert.equal(next.trimStartSec, 1);
    assert.equal(next.trimEndSec, 4);
    assert.equal(next.sourceDurationSec, 8.02);
  },
);
await check("a deliberate non-placeholder duration is left alone", () => {
  const next = U.applySourceDuration(
    clip({ durationSec: 6, trimEndSec: 6 }),
    8.02,
  );
  assert.equal(next.durationSec, 6);
  assert.equal(next.sourceDurationSec, 8.02);
});
await check(
  "an optional field that arrives as null reads as unset (observed live)",
  () => {
    // A server that emitted `"sourceDurationSec": null` made every seeded clip
    // look already probed, so the real clip lengths were never adopted.
    const seeded = {
      ...clip({ durationSec: 4, trimEndSec: 4, clipId: 42 }),
      sourceDurationSec: null,
    };
    const next = U.applySourceDuration(seeded, 6.292);
    assert.equal(next.durationSec, 6.292);
    assert.equal(next.trimEndSec, 6.292);
  },
);
await check(
  "Calliope: a seeded project clip is a placeholder at any planned length",
  () => {
    // The server seed trusts the planned integer duration; the probe corrects it.
    const next = U.applySourceDuration(
      clip({ durationSec: 6, trimEndSec: 6, clipId: 42 }),
      7.5,
    );
    assert.equal(next.durationSec, 7.5);
    assert.equal(next.trimEndSec, 7.5);
  },
);
await check(
  "a probe correction propagates down an automatic contiguous run",
  () => {
    const initial = [
      clip({ id: "a", durationSec: 5, trimEndSec: 5, clipId: 1 }),
      clip({ id: "b", startSec: 5, durationSec: 5, trimEndSec: 5, clipId: 2 }),
      clip({ id: "c", startSec: 10, durationSec: 5, trimEndSec: 5, clipId: 3 }),
    ];
    const reconciler = U.createDurationReconciler(initial);
    const out = reconciler.reconcile(initial, (c) =>
      c.id === "a" ? 8 : undefined,
    );
    assert.equal(out[0].durationSec, 8);
    assert.equal(out[1].startSec, 8);
    assert.equal(out[2].startSec, 13);
  },
);
await check("corrections stop at a manually positioned clip", () => {
  const initial = [
    clip({ id: "a", durationSec: 5, trimEndSec: 5, clipId: 1 }),
    clip({ id: "b", startSec: 5, durationSec: 5, trimEndSec: 5, clipId: 2 }),
  ];
  const reconciler = U.createDurationReconciler(initial);
  const moved = [initial[0], { ...initial[1], startSec: 20 }];
  reconciler.recordEdits(initial, moved);
  const out = reconciler.reconcile(moved, (c) =>
    c.id === "a" ? 8 : undefined,
  );
  assert.equal(out[0].durationSec, 8);
  assert.equal(out[1].startSec, 20);
});
await check(
  "a manual trim is remembered and never resized by a later probe",
  () => {
    const initial = [clip({ id: "a", durationSec: 5, trimEndSec: 5 })];
    const reconciler = U.createDurationReconciler(initial);
    const trimmed = [clip({ id: "a", durationSec: 2, trimEndSec: 2 })];
    reconciler.recordEdits(initial, trimmed);
    const out = reconciler.reconcile(trimmed, () => 9);
    assert.equal(out[0].durationSec, 2);
    assert.equal(out[0].sourceDurationSec, 9);
  },
);

console.log("split / close gaps / overlaps");
await check("split divides a clip at the playhead, speed-aware", () => {
  const [left, right] = U.splitClipAtTime(
    [
      clip({
        startSec: 2,
        durationSec: 6,
        trimStartSec: 1,
        trimEndSec: 7,
        speed: 2,
      }),
    ],
    "c1",
    5,
  );
  assert.equal(left.durationSec, 3);
  assert.equal(left.startSec, 2);
  assert.equal(left.trimStartSec, 1);
  assert.equal(left.trimEndSec, 7); // 1 + 3 s × 2×
  assert.equal(right.startSec, 5);
  assert.equal(right.durationSec, 3);
  assert.equal(right.trimStartSec, 7);
  assert.equal(right.transitionIn, "none");
  assert.equal(right.clipId, undefined);
  assert.equal(right.id, "c1-s500");
});
await check("split refuses within 0.1 s of either edge", () => {
  const clips = [clip({ startSec: 0, durationSec: 4 })];
  assert.equal(U.splitClipAtTime(clips, "c1", 0.05), clips);
  assert.equal(U.splitClipAtTime(clips, "c1", 3.95), clips);
  assert.equal(U.splitClipAtTime(clips, "nope", 2), clips);
});
await check("Close Gaps compacts only the video track, in time order", () => {
  const out = U.rippleCompactVideoTrack([
    clip({ id: "late", startSec: 20, durationSec: 2 }),
    clip({
      id: "bgm",
      track: "audio-bgm",
      kind: "audio",
      startSec: 7,
      durationSec: 3,
    }),
    clip({ id: "early", startSec: 3, durationSec: 4 }),
  ]);
  assert.equal(out.find((c) => c.id === "early").startSec, 0);
  assert.equal(out.find((c) => c.id === "late").startSec, 4);
  assert.equal(out.find((c) => c.id === "bgm").startSec, 7);
});
await check(
  "Calliope: overlapping video clips are counted for the UI warning",
  () => {
    assert.equal(
      U.countVideoOverlaps([
        clip({ id: "a", startSec: 0, durationSec: 5 }),
        clip({ id: "b", startSec: 5, durationSec: 5 }),
      ]),
      0,
    );
    assert.equal(
      U.countVideoOverlaps([
        clip({ id: "b", startSec: 4, durationSec: 5 }),
        clip({ id: "a", startSec: 0, durationSec: 5 }),
      ]),
      1,
    );
  },
);

console.log("subtitles");
await check(
  "hidden and blank cues are excluded from preview and export",
  () => {
    const cues = [
      { id: "a", startSec: 0, endSec: 1, text: "Hi" },
      { id: "b", startSec: 1, endSec: 2, text: "   " },
    ];
    const hidden = doc({
      clips: [clip()],
      subtitles: cues,
      burnSubtitles: false,
    });
    assert.equal(U.findActiveClipsAtTime(hidden, 0.5).subtitles.length, 0);
    assert.equal(U.buildExportTimeline(hidden).subtitles.length, 0);
    const shown = doc({
      clips: [clip()],
      subtitles: cues,
      burnSubtitles: true,
    });
    assert.deepEqual(
      U.findActiveClipsAtTime(shown, 0.5).subtitles.map((s) => s.id),
      ["a"],
    );
    assert.equal(U.buildExportTimeline(shown).subtitles.length, 1);
  },
);
await check("Calliope: the three cue destinations and their defaults", () => {
  const cues = [{ id: "a", startSec: 0, endSec: 1, text: "Hi" }];
  assert.equal(U.subtitleMode(doc({ subtitles: [] })), "off");
  assert.equal(U.subtitleMode(doc({ subtitles: cues })), "burn"); // opentv default
  assert.equal(
    U.subtitleMode(doc({ subtitles: cues, burnSubtitles: false })),
    "off",
  );
  assert.equal(
    U.subtitleMode(
      doc({ subtitles: cues, burnSubtitles: false, softSubtitles: true }),
    ),
    "soft",
  );
  const soft = U.withSubtitleMode(doc({ subtitles: cues }), "soft");
  assert.deepEqual([soft.burnSubtitles, soft.softSubtitles], [false, true]);
  // The export projection must never flip a soft-track cut to burned.
  assert.equal(U.buildExportTimeline(soft).burnSubtitles, false);
  const burned = U.buildExportTimeline(
    U.withSubtitleMode(doc({ subtitles: cues }), "burn"),
  );
  assert.equal(burned.burnSubtitles, true);
  // Soft cues stay visible in the preview, unlike opentv's "off".
  assert.equal(U.findActiveClipsAtTime(soft, 0.5).subtitles.length, 1);
});

console.log("active frame at the playhead");
await check(
  "the active clip and its audio are the ones under the playhead",
  () => {
    const t = doc({
      clips: [
        clip({ id: "a", startSec: 0, durationSec: 5 }),
        clip({ id: "b", startSec: 5, durationSec: 5 }),
        clip({
          id: "vo",
          track: "audio-vo",
          kind: "audio",
          startSec: 6,
          durationSec: 2,
        }),
        clip({
          id: "mute",
          track: "audio-vo",
          kind: "audio",
          startSec: 6,
          durationSec: 2,
          muted: true,
        }),
      ],
    });
    const at = U.findActiveClipsAtTime(t, 6.5);
    assert.equal(at.video.activeClip.id, "b");
    assert.equal(at.video.outgoingClip, null);
    assert.deepEqual(
      at.audioClips.map((c) => c.id),
      ["vo"],
    );
    assert.equal(U.findActiveClipsAtTime(t, 99).video.activeClip, null);
  },
);
await check(
  "a transition shows the outgoing clip for its window, clamped to 45%",
  () => {
    const t = doc({
      clips: [
        clip({ id: "a", startSec: 0, durationSec: 5 }),
        clip({
          id: "b",
          startSec: 5,
          durationSec: 1,
          transitionIn: "fade",
          transitionDurationSec: 0.8,
        }),
      ],
    });
    const early = U.findActiveClipsAtTime(t, 5.1).video;
    assert.equal(early.outgoingClip.id, "a");
    assert.equal(early.transitionType, "fade");
    // The 0.8 s request shrinks to 45 % of the 1 s clip: 0.45 s.
    assert.ok(near(early.transitionProgress, 0.1 / 0.45));
    assert.equal(U.findActiveClipsAtTime(t, 5.6).video.outgoingClip, null);
  },
);
await check(
  "the clip's media time follows speed and never passes the source end",
  () => {
    assert.equal(
      U.computeClipTargetTime(
        { startSec: 10, trimStartSec: 2, speed: 2 },
        11.5,
      ),
      5,
    );
    assert.equal(
      U.computeClipTargetTime(
        { startSec: 0, trimStartSec: 0, speed: 1 },
        50,
        8,
      ),
      7.98,
    );
  },
);
await check(
  "splittable lookup prefers the selection, then video > voice > BGM > SFX",
  () => {
    const clips = [
      clip({
        id: "sfx",
        track: "audio-sfx",
        kind: "audio",
        startSec: 0,
        durationSec: 4,
      }),
      clip({
        id: "vo",
        track: "audio-vo",
        kind: "audio",
        startSec: 0,
        durationSec: 4,
      }),
      clip({ id: "v", startSec: 0, durationSec: 4 }),
    ];
    assert.equal(U.findSplittableClipAtTime(clips, 2).id, "v");
    assert.equal(U.findSplittableClipAtTime(clips, 2, "sfx").id, "sfx");
    assert.equal(U.findSplittableClipAtTime(clips, 3.95), null);
    assert.equal(U.findSplittableClipAtTime(clips, Number.NaN), null);
  },
);

console.log("color grade preview");
await check("presets and custom sliders compose into one CSS filter", () => {
  assert.equal(U.getPreviewCssFilter(clip()), "none");
  assert.equal(
    U.getPreviewCssFilter(clip({ filterPreset: "noir" })),
    "grayscale(1) contrast(1.15)",
  );
  assert.equal(
    U.getPreviewCssFilter(clip({ filterPreset: "warm" })),
    "sepia(0.18) saturate(1.14) brightness(1.02)",
  );
  assert.equal(
    U.getPreviewCssFilter(
      clip({ brightness: 0.2, contrast: 1.5, saturation: 0 }),
    ),
    "brightness(1.200) contrast(1.500) saturate(0.000)",
  );
});

console.log("timecode, zoom and ruler");
await check("timecode is mm:ss.ff at the timeline's fps", () => {
  assert.equal(U.formatTimecode(0, 24), "00:00.00");
  assert.equal(U.formatTimecode(61.5, 24), "01:01.12");
  assert.equal(U.formatTimecode(-3, 24), "00:00.00");
  assert.equal(U.formatTimecode(1, 1), "00:01.00");
});
await check("the zoom slider is logarithmic and round-trips", () => {
  assert.equal(U.pxPerSecToZoomSlider(U.MIN_TIMELINE_PX_PER_SEC), 0);
  assert.equal(U.pxPerSecToZoomSlider(U.MAX_TIMELINE_PX_PER_SEC), 100);
  for (const slider of [0, 17, 50, 83, 100]) {
    const px = U.zoomSliderToPxPerSec(slider);
    assert.ok(
      Math.abs(U.pxPerSecToZoomSlider(px) - slider) <= 1,
      `${slider} → ${px}`,
    );
  }
  assert.equal(U.zoomSliderToPxPerSec(-5), U.MIN_TIMELINE_PX_PER_SEC);
});
await check("Ctrl+wheel zoom is exponential and clamped", () => {
  assert.ok(U.computeZoomedPxPerSec(72, -100) > 72);
  assert.ok(U.computeZoomedPxPerSec(72, 100) < 72);
  assert.equal(U.computeZoomedPxPerSec(72, 0), 72);
  assert.equal(U.computeZoomedPxPerSec(599, -5000), U.MAX_TIMELINE_PX_PER_SEC);
});
await check(
  "Fit covers the content with 15 % headroom inside the viewport",
  () => {
    // (720 - 48) / (10 × 1.15) = 58.4 px/s
    assert.equal(U.computeFitPxPerSec(10, 720), 58.4);
    assert.equal(U.computeFitPxPerSec(0, 720), U.computeFitPxPerSec(0.3, 720));
    // A very long cut cannot zoom out past the timeline's floor.
    assert.equal(U.computeFitPxPerSec(10000, 720), U.MIN_TIMELINE_PX_PER_SEC);
  },
);
await check(
  "ruler ticks grow with zoom; labels switch to tenths under a second",
  () => {
    // The first candidate whose major tick spans ≥ 72 px wins.
    assert.equal(U.computeRulerTickStep(72).majorSec, 1);
    assert.equal(U.computeRulerTickStep(6).majorSec, 15);
    assert.equal(U.computeRulerTickStep(600).majorSec, 0.2);
    assert.equal(U.formatRulerTime(61.4, 1), "1:01");
    assert.equal(U.formatRulerTime(1.5, 0.1), "0:01.5");
  },
);
await check(
  "content end is the last clip or cue end, and the timeline is ≥ 5 s",
  () => {
    const t = doc({
      clips: [clip({ startSec: 1, durationSec: 2 })],
      subtitles: [{ id: "s", startSec: 0, endSec: 9, text: "x" }],
    });
    assert.equal(U.computeActualContentEndSec(t), 9);
    assert.equal(U.computeTimelineDuration(t), 9);
    assert.equal(U.computeTimelineDuration(doc()), 5);
  },
);

console.log("autosave queue");
const tick = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
await check(
  "writes are debounced and only the newest snapshot is written",
  async () => {
    const writes = [];
    const statuses = [];
    const queue = createSaveQueue({
      write: async (snapshot) => {
        writes.push(snapshot);
        await tick(5);
      },
      onStatus: (s) => statuses.push(s),
      debounceMs: 8,
    });
    queue.enqueue("v1");
    queue.enqueue("v2");
    queue.enqueue("v3");
    assert.equal(queue.getStatus(), "syncing");
    await queue.flush();
    assert.deepEqual(writes, ["v3"]);
    assert.equal(queue.getStatus(), "synced");
    assert.equal(statuses.at(-1), "synced");
    queue.dispose();
  },
);
await check("a failed write retries with backoff and recovers", async () => {
  let attempts = 0;
  const queue = createSaveQueue({
    write: async () => {
      attempts += 1;
      if (attempts < 3) throw new Error("offline");
    },
    backoffMs: [4, 4, 4],
    debounceMs: 1,
  });
  queue.enqueue("v1");
  await tick(6);
  assert.equal(queue.getStatus(), "error");
  assert.equal(attempts, 1);
  await tick(30);
  assert.equal(attempts, 3);
  assert.equal(queue.getStatus(), "synced");
  queue.dispose();
});
await check(
  "flush surfaces the write error instead of exporting a stale cut",
  async () => {
    const queue = createSaveQueue({
      write: async () => {
        throw new Error("offline");
      },
      debounceMs: 1,
    });
    queue.enqueue("v1");
    await assert.rejects(queue.flush(), /offline/);
    assert.equal(queue.getStatus(), "error");
    queue.dispose();
  },
);
await check(
  "a 409 conflict is never retried and hands control back",
  async () => {
    let writes = 0;
    let conflicts = 0;
    const queue = createSaveQueue({
      write: async () => {
        writes += 1;
        throw new Error("409: stale");
      },
      isConflict: (error) => error.message.startsWith("409"),
      onConflict: () => {
        conflicts += 1;
      },
      backoffMs: [4, 4],
      debounceMs: 1,
    });
    queue.enqueue("v1");
    await queue.flush();
    assert.equal(writes, 1);
    assert.equal(conflicts, 1);
    assert.equal(queue.getStatus(), "synced");
    await tick(20);
    assert.equal(writes, 1);
    queue.dispose();
  },
);
await check(
  "a newer edit staged during a failed write supersedes the retry",
  async () => {
    const writes = [];
    const queue = createSaveQueue({
      write: async (snapshot) => {
        writes.push(snapshot);
        throw new Error("offline");
      },
      backoffMs: [40, 40],
      debounceMs: 2,
    });
    queue.enqueue("old");
    await tick(8);
    assert.equal(queue.getStatus(), "error");
    queue.enqueue("new");
    await tick(8);
    assert.deepEqual(writes, ["old", "new"]);
    queue.dispose();
  },
);

if (failures) {
  console.error(`\n${failures} editor-timeline check(s) failed.`);
  process.exit(1);
}
console.log("\neditor-timeline checks passed.");
