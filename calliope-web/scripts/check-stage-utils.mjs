#!/usr/bin/env node
/**
 * Regression guard for the Director Desk's pure stage logic (ported from
 * nexu-io/opentv, Apache-2.0): focal↔FOV on the 24 mm sensor, formations,
 * the deterministic prompt builder, the camera-gate math, and keyframe track
 * sampling.
 *
 * The helpers are bundled with esbuild so the TypeScript under test is the
 * code the app ships. Run with `npm test`.
 */
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));
const LIB = join(HERE, "..", "src", "lib", "stage");

async function load(name, external = []) {
  const out = await build({
    entryPoints: [join(LIB, `${name}.ts`)],
    bundle: true,
    format: "esm",
    platform: "node",
    external,
    write: false,
  });
  const file = join(mkdtempSync(join(tmpdir(), `stage-${name}-`)), `${name}.mjs`);
  writeFileSync(file, out.outputFiles[0].text);
  return import(pathToFileURL(file).href);
}

const SB = await load("sceneBuilder");
const TR = await load("sampleStageTrack");
const ENGINE = await load("stageEngine");

let failures = 0;
async function check(name, fn) {
  try {
    await fn();
    console.log(`  ok   ${name}`);
  } catch (err) {
    failures++;
    console.error(`  FAIL ${name}`);
    console.error(`       ${err.message}`);
  }
}

await check("focal length ↔ FOV on the 24 mm sensor", () => {
  assert.equal(SB.focalLengthToFov(24), 53.1);
  assert.equal(SB.focalLengthToFov(50), 27);
  for (const mm of [16, 24, 35, 50, 85, 135]) {
    assert.ok(Math.abs(SB.fovToFocalLength(SB.focalLengthToFov(mm)) - mm) <= 1, `${mm}mm roundtrip`);
  }
  assert.equal(SB.focalLengthToFov(1), SB.focalLengthToFov(10)); // clamped at 10 mm
  assert.ok(Number.isFinite(SB.focalLengthToFov(NaN)));
});

await check("formations place slots and stack overflow actors", () => {
  const actors = Array.from({ length: 5 }, (_, i) => ({
    id: `a${i}`,
    label: `Actor ${String.fromCharCode(65 + i)}`,
    color: "#22d3ee",
    position: [9, 0, 9],
    rotationY: 0,
  }));
  const placed = SB.applyFormationActors(actors, "standoff");
  assert.deepEqual(placed[0].position, [-1.55, 0, 0]);
  assert.equal(placed[1].rotationY, Math.PI);
  assert.equal(placed[1].posePreset, "action");
  assert.ok(Math.abs(placed[3].position[2] - -2.1) < 1e-9);
  assert.ok(Math.abs(placed[4].position[2] - -2.8) < 1e-9);
});

await check("prompt builder: environment, cast, lighting, cameras", () => {
  const cyber = SB.buildSceneFromPrompt("rainy cyber street, two actors arguing", false);
  assert.equal(cyber.lightingPreset, "cyber");
  assert.equal(cyber.props.length, 4);
  assert.equal(cyber.actors.length, 2);
  assert.deepEqual(
    cyber.cameras.map((c) => c.id),
    ["cam-1", "cam-2", "cam-3", "cam-4"],
  );
  assert.equal(cyber.cameras[0].fov, SB.focalLengthToFov(24));

  const trio = SB.buildSceneFromPrompt("三人围合对峙", true);
  assert.equal(trio.actors.length, 3);
  assert.ok(trio.actors[0].label.startsWith("角色"));

  const soloSit = SB.buildSceneFromPrompt("solo character sitting at a desk", false);
  assert.equal(soloSit.actors.length, 1);
  assert.equal(soloSit.actors[0].posePreset, "sit");

  const top = SB.buildSceneFromPrompt("top-down view of a room", false);
  assert.equal(top.cameras[2].label, "Cam 3 Top");
  assert.equal(top.cameras[2].focalLengthMm, 24);

  const pavilion = SB.buildSceneFromPrompt("ancient pavilion at sunset", false);
  assert.equal(pavilion.lightingPreset, "golden");
  assert.equal(pavilion.props.length, 5);
});

await check("camera gate math keeps the aspect inside the viewport", () => {
  const wide = ENGINE.computeCameraGateSize(900, 500, "16:9");
  assert.ok(wide.width <= 900 - 32 && wide.height <= 500 - 32);
  assert.ok(Math.abs(wide.width / wide.height - 16 / 9) < 0.02);
  const vertical = ENGINE.computeCameraGateSize(900, 500, "9:16");
  assert.ok(Math.abs(vertical.width / vertical.height - 9 / 16) < 0.02);
  assert.ok(vertical.height <= 500 - 32);
});

await check("track sampling interpolates positions and angles smoothly", () => {
  const actorTrack = [
    { id: "k0", time: 0, position: [0, 0, 0], rotationY: 0 },
    { id: "k1", time: 2, position: [4, 0, 0], rotationY: Math.PI / 2 },
  ];
  const start = TR.sampleActorTrack(actorTrack, 0);
  assert.deepEqual(start.position, [0, 0, 0]);
  const mid = TR.sampleActorTrack(actorTrack, 1);
  assert.ok(Math.abs(mid.position[0] - 2) < 1e-9); // smoothstep(0.5) = 0.5
  assert.equal(mid.position[1], 0);
  assert.ok(Math.abs(mid.rotationY - Math.PI / 4) < 1e-9);
  const end = TR.sampleActorTrack(actorTrack, 5);
  assert.deepEqual(end.position, [4, 0, 0]);
  assert.equal(TR.sampleActorTrack([], 1), null);

  const cameraTrack = [
    { id: "c0", time: 0, position: [0, 1, 5], target: [0, 1, 0], focalLengthMm: 24 },
    { id: "c1", time: 4, position: [4, 1, 5], target: [0, 1, 0], focalLengthMm: 85 },
  ];
  const camMid = TR.sampleCameraTrack(cameraTrack, 2);
  assert.ok(Math.abs(camMid.position[0] - 2) < 1e-9);
  assert.equal(camMid.position[1], 1);
  assert.ok(camMid.focalLengthMm > 24 && camMid.focalLengthMm < 85);
  assert.equal(camMid.fov, SB.focalLengthToFov(camMid.focalLengthMm));
  assert.equal(TR.sampleCameraTrack([], 2), null);
});

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log("\nAll stage checks passed.");
