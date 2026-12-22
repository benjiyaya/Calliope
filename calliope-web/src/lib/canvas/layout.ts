/**
 * Pure geometry helpers for the Canvas workspace (align / spawn / dock /
 * quick-connect placement). Framework-free so `scripts/check-canvas-layout.mjs`
 * can test them with the code the app ships.
 *
 * Conventions follow nexu-io/opentv's canvas (`shared/canvas-graph.ts`):
 * multi-select alignment keeps one axis of each node and shares the edge /
 * center / even spacing of the rest; spawned cards never overlap an existing
 * card; floating panels flip when they don't fit.
 */

export type AlignMode = 'left' | 'top' | 'center-y' | 'distribute-x';

export interface Rect {
	x: number;
	y: number;
	w: number;
	h: number;
}

export interface LayoutNode {
	id: string;
	x: number;
	y: number;
	w: number;
	h: number;
}

export interface Point {
	x: number;
	y: number;
}

export interface Viewport {
	x: number;
	y: number;
	zoom: number;
}

function clamp(value: number, low: number, high: number): number {
	return Math.min(Math.max(value, low), Math.max(low, high));
}

/** Screen (client) coordinates → flow coordinates. */
export function screenToFlow(point: Point, viewport: Viewport): Point {
	return {
		x: (point.x - viewport.x) / viewport.zoom,
		y: (point.y - viewport.y) / viewport.zoom,
	};
}

/** Flow coordinates → screen coordinates. */
export function flowToScreen(point: Point, viewport: Viewport): Point {
	return {
		x: point.x * viewport.zoom + viewport.x,
		y: point.y * viewport.zoom + viewport.y,
	};
}

/** Align / distribute a selection. Returns the new (x, y) per node id. */
export function alignNodes(nodes: LayoutNode[], mode: AlignMode): Record<string, Point> {
	const out: Record<string, Point> = {};
	if (nodes.length < 2) return out;
	const rects = nodes.map((n) => ({
		id: n.id,
		x: n.x,
		y: n.y,
		w: Math.max(1, n.w),
		h: Math.max(1, n.h),
	}));
	if (mode === 'left') {
		const min = Math.min(...rects.map((r) => r.x));
		for (const r of rects) out[r.id] = { x: min, y: r.y };
	} else if (mode === 'top') {
		const min = Math.min(...rects.map((r) => r.y));
		for (const r of rects) out[r.id] = { x: r.x, y: min };
	} else if (mode === 'center-y') {
		const center = rects.reduce((sum, r) => sum + r.y + r.h / 2, 0) / rects.length;
		for (const r of rects) out[r.id] = { x: r.x, y: Math.round(center - r.h / 2) };
	} else {
		// distribute-x: first and last stay put, the rest spread evenly by center.
		const sorted = [...rects].sort((a, b) => a.x + a.w / 2 - (b.x + b.w / 2));
		const first = sorted[0];
		const last = sorted[sorted.length - 1];
		const start = first.x + first.w / 2;
		const end = last.x + last.w / 2;
		const step = (end - start) / (sorted.length - 1);
		sorted.forEach((r, i) => {
			const cx = i === 0 ? start : i === sorted.length - 1 ? end : start + step * i;
			out[r.id] = { x: Math.round(cx - r.w / 2), y: r.y };
		});
	}
	return out;
}

function overlaps(a: Rect, b: Rect, margin = 16): boolean {
	return (
		a.x < b.x + b.w + margin &&
		a.x + a.w + margin > b.x &&
		a.y < b.y + b.h + margin &&
		a.y + a.h + margin > b.y
	);
}

/**
 * Where a newly spawned card lands: the viewport center (flow coords), nudged
 * diagonally by 36 px steps until it does not overlap any existing node.
 */
export function spawnPosition(
	viewport: Viewport,
	viewSize: { w: number; h: number },
	existing: Rect[],
	size: { w: number; h: number },
	origin?: Point,
): Point {
	const center = origin ?? screenToFlow({ x: viewSize.w / 2, y: viewSize.h / 2 }, viewport);
	let x = Math.round(center.x - size.w / 2);
	let y = Math.round(center.y - size.h / 2);
	for (let step = 0; step < 40; step++) {
		const candidate: Rect = { x, y, w: size.w, h: size.h };
		if (!existing.some((rect) => overlaps(candidate, rect))) return { x, y };
		x += 36;
		y += 36;
	}
	return { x, y };
}

export interface FloatingPlacement {
	x: number;
	y: number;
	side: 'below' | 'above' | 'right' | 'left';
}

/**
 * Floating dock/panel placement next to an anchor rect: prefer below it, flip
 * above, then beside right, then left; always clamped inside the viewport.
 */
export function placeFloating(
	anchor: Rect,
	panel: { w: number; h: number },
	viewport: { w: number; h: number },
	gap = 12,
	margin = 8,
): FloatingPlacement {
	const clampX = (x: number) => clamp(x, margin, viewport.w - panel.w - margin);
	const clampY = (y: number) => clamp(y, margin, viewport.h - panel.h - margin);
	const belowY = anchor.y + anchor.h + gap;
	if (belowY + panel.h <= viewport.h - margin) {
		return { x: clampX(anchor.x + anchor.w / 2 - panel.w / 2), y: belowY, side: 'below' };
	}
	const aboveY = anchor.y - gap - panel.h;
	if (aboveY >= margin) {
		return { x: clampX(anchor.x + anchor.w / 2 - panel.w / 2), y: aboveY, side: 'above' };
	}
	const rightX = anchor.x + anchor.w + gap;
	if (rightX + panel.w <= viewport.w - margin) {
		return { x: rightX, y: clampY(anchor.y + anchor.h / 2 - panel.h / 2), side: 'right' };
	}
	const leftX = anchor.x - gap - panel.w;
	if (leftX >= margin) {
		return { x: leftX, y: clampY(anchor.y + anchor.h / 2 - panel.h / 2), side: 'left' };
	}
	return {
		x: clampX(anchor.x + anchor.w / 2 - panel.w / 2),
		y: clampY(belowY),
		side: 'below',
	};
}

/** Quick-connect / context menu placement at a pointer, flipped to stay on screen. */
export function placeMenuAt(
	point: Point,
	menu: { w: number; h: number },
	viewport: { w: number; h: number },
	margin = 8,
): Point {
	let x = point.x;
	let y = point.y;
	if (x + menu.w > viewport.w - margin) x = point.x - menu.w;
	if (y + menu.h > viewport.h - margin) y = point.y - menu.h;
	return {
		x: clamp(x, margin, viewport.w - menu.w - margin),
		y: clamp(y, margin, viewport.h - menu.h - margin),
	};
}
