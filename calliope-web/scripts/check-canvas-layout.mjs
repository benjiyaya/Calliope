#!/usr/bin/env node
/**
 * Regression guard for the Canvas workspace layout math (`lib/canvas/layout.ts`):
 * multi-select align / distribute, non-overlapping spawn placement, floating
 * dock placement (below → above → right → left → clamped) and context-menu
 * placement at a pointer.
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
const LIB = join(HERE, "..", "src", "lib", "canvas");

const out = await build({
	entryPoints: [join(LIB, "layout.ts")],
	bundle: true,
	format: "esm",
	platform: "node",
	write: false,
});
const file = join(mkdtempSync(join(tmpdir(), "canvas-layout-")), "layout.mjs");
writeFileSync(file, out.outputFiles[0].text);
const L = await import(pathToFileURL(file).href);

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

const rect = (id, x, y, w = 200, h = 120) => ({ id, x, y, w, h });

await check("align left / top / center-y share the edge or center", () => {
	const nodes = [rect("a", 10, 40), rect("b", 200, 100, 240, 160), rect("c", 90, 10)];
	const left = L.alignNodes(nodes, "left");
	assert.equal(left.a.x, 10);
	assert.equal(left.b.x, 10);
	assert.equal(left.c.x, 10);
	assert.equal(left.b.y, 100, "left alignment keeps y");

	const top = L.alignNodes(nodes, "top");
	assert.equal(top.a.y, 10);
	assert.equal(top.b.y, 10);
	assert.equal(top.c.y, 10);
	assert.equal(top.b.x, 200, "top alignment keeps x");

	const center = L.alignNodes(nodes, "center-y");
	// centers: a=100, b=180, c=70 → avg 116.67
	const expectedCenter = (100 + 180 + 70) / 3;
	for (const [id, pos] of Object.entries(center)) {
		const n = nodes.find((r) => r.id === id);
		assert.ok(Math.abs(pos.y + n.h / 2 - expectedCenter) <= 1, `${id} centered`);
	}
});

await check("distribute-x spreads centers evenly and pins the ends", () => {
	const nodes = [rect("a", 0, 5), rect("b", 80, 9), rect("c", 600, 3)];
	const out = L.alignNodes(nodes, "distribute-x");
	// centers originally: a=100, c=700 → middle center = 400 → x = 300.
	assert.equal(out.a.x, 0);
	assert.equal(out.c.x, 600);
	assert.equal(out.b.x, 300);
	assert.equal(out.b.y, 9, "y is untouched");
	assert.deepEqual(L.alignNodes([rect("only", 0, 0)], "left"), {});
});

await check("spawnPosition never overlaps an existing card", () => {
	const viewport = { x: 0, y: 0, zoom: 1 };
	const size = { w: 232, h: 170 };
	// Existing card sitting exactly where the spawn center would land.
	const existing = [rect("a", 384, 265, 232, 170)];
	const first = L.spawnPosition(viewport, { w: 1000, h: 700 }, [], size);
	assert.ok(first.x >= 0 && first.y >= 0);
	const placed = L.spawnPosition(viewport, { w: 1000, h: 700 }, existing, size);
	const overlaps = !(
		placed.x + size.w + 16 <= existing[0].x ||
		placed.x >= existing[0].x + existing[0].w + 16 ||
		placed.y + size.h + 16 <= existing[0].y ||
		placed.y >= existing[0].y + existing[0].h + 16
	);
	assert.equal(overlaps, false, `spawn ${JSON.stringify(placed)} overlaps`);
	// Repeated spawns with the previous one added keep stepping diagonally.
	const second = L.spawnPosition(viewport, { w: 1000, h: 700 }, [...existing, rect("b", placed.x, placed.y, size.w, size.h)], size);
	assert.ok(second.x !== placed.x || second.y !== placed.y);
});

await check("spawnPosition honors a pointer origin (flow coords)", () => {
	const placed = L.spawnPosition({ x: 0, y: 0, zoom: 1 }, { w: 1200, h: 800 }, [], { w: 200, h: 100 }, { x: 300, y: 200 });
	assert.deepEqual(placed, { x: 200, y: 150 });
});

await check("placeFloating prefers below, flips above, then beside, then clamps", () => {
	const vp = { w: 1200, h: 800 };
	const panel = { w: 380, h: 260 };
	const below = L.placeFloating({ x: 400, y: 200, w: 232, h: 170 }, panel, vp);
	assert.equal(below.side, "below");
	assert.equal(below.y, 200 + 170 + 12);
	assert.equal(below.x, Math.round(400 + 116 - 190));

	// Near the bottom: not enough room below → flips above.
	const above = L.placeFloating({ x: 400, y: 600, w: 232, h: 160 }, panel, vp);
	assert.equal(above.side, "above");
	assert.ok(above.y + panel.h < 600 + 160);

	// No room above or below → beside.
	const beside = L.placeFloating({ x: 300, y: 50, w: 232, h: 490 }, panel, vp);
	assert.equal(beside.side, "right");
	assert.ok(beside.x >= 300 + 232 && beside.x + panel.w <= vp.w);

	// Never leaves the viewport.
	const edge = L.placeFloating({ x: 1100, y: 700, w: 232, h: 120 }, panel, vp);
	assert.ok(edge.x >= 8 && edge.x + panel.w <= vp.w - 8 + 1, `x ${edge.x}`);
	assert.ok(edge.y >= 8 && edge.y + panel.h <= vp.h - 8 + 1, `y ${edge.y}`);
});

await check("placeMenuAt flips and clamps at the viewport edges", () => {
	const vp = { w: 1000, h: 700 };
	const menu = { w: 280, h: 300 };
	assert.deepEqual(L.placeMenuAt({ x: 100, y: 100 }, menu, vp), { x: 100, y: 100 });
	const flipped = L.placeMenuAt({ x: 950, y: 650 }, menu, vp);
	assert.equal(flipped.x, 950 - 280);
	assert.equal(flipped.y, 650 - 300);
	const clamped = L.placeMenuAt({ x: 5, y: -20 }, menu, vp);
	assert.ok(clamped.x >= 8 && clamped.y >= 8);
});

await check("coordinate conversions round-trip", () => {
	const vp = { x: 40, y: -60, zoom: 1.5 };
	const flow = L.screenToFlow({ x: 340, y: 240 }, vp);
	const screen = L.flowToScreen(flow, vp);
	assert.ok(Math.abs(screen.x - 340) < 1e-9 && Math.abs(screen.y - 240) < 1e-9);
});

if (failures > 0) {
	console.error(`\n${failures} check(s) failed`);
	process.exit(1);
}
console.log("\nAll canvas layout checks passed.");
