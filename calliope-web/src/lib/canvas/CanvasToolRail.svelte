<script lang="ts">
	/**
	 * Left canvas tool rail (54 px): Node list, Asset library, Add node, Tools.
	 * Clicking the active rail button again closes the floating drawer.
	 */
	import { t } from '$lib/i18n.svelte';

	export type DrawerId = 'nodes' | 'assets' | 'add' | 'tools';

	interface Props {
		active: DrawerId | null;
		counts?: Partial<Record<DrawerId, number>>;
		onSelect: (id: DrawerId | null) => void;
	}

	let { active, counts = {}, onSelect }: Props = $props();

	const ITEMS: Array<{ id: DrawerId; key: string; glyph: string }> = [
		{ id: 'nodes', key: 'canvas.drawer.nodes', glyph: 'M2 4h12M2 8h12M2 12h12' },
		{ id: 'assets', key: 'canvas.drawer.assets', glyph: 'M2 3h12v10H2zM5 10l2.5-2.5L10 10l1.5-1.5L13 10' },
		{ id: 'add', key: 'canvas.drawer.add', glyph: 'M8 3v10M3 8h10' },
		{ id: 'tools', key: 'canvas.drawer.tools', glyph: 'M3 4h10M3 8h10M3 12h6' },
	];
</script>

<nav class="cv-rail" aria-label={t('canvas.toolRail')} data-testid="canvas-tool-rail">
	{#each ITEMS as item (item.id)}
		{@const count = counts[item.id]}
		<button
			type="button"
			class="cv-rail-btn"
			class:active={active === item.id}
			title={t(item.key)}
			data-testid={`canvas-rail-${item.id}`}
			onclick={() => onSelect(active === item.id ? null : item.id)}
		>
			<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" aria-hidden="true">
				<path d={item.glyph} />
			</svg>
			<span>{t(item.key)}</span>
			{#if count != null && count > 0}
				<span class="cv-rail-count">{count}</span>
			{/if}
		</button>
	{/each}
</nav>

<style>
	.cv-rail {
		position: absolute;
		left: 8px;
		top: 50%;
		transform: translateY(-50%);
		z-index: 23;
		width: 54px;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 6px;
		padding: 6px 4px;
		background: color-mix(in srgb, var(--bg-elevated) 92%, transparent);
		border: 1px solid var(--border);
		border-radius: 14px;
		box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
	}
	.cv-rail-btn {
		position: relative;
		width: 44px;
		height: 44px;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 2px;
		border: 0;
		border-radius: 9px;
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 8.5px;
		font-weight: 600;
		cursor: pointer;
		padding: 2px;
	}
	.cv-rail-btn:hover {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	.cv-rail-btn.active {
		background: color-mix(in srgb, var(--accent) 32%, var(--bg-surface));
		color: var(--text-primary);
	}
	.cv-rail-count {
		position: absolute;
		top: 2px;
		right: 2px;
		min-width: 14px;
		height: 14px;
		padding: 0 3px;
		border-radius: 999px;
		background: var(--accent);
		color: #fff;
		font-size: 8.5px;
		line-height: 14px;
		text-align: center;
	}
</style>
