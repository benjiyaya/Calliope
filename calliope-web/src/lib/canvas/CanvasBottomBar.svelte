<script lang="ts">
	/**
	 * Canvas bottom bar: select / hand tool, zoom popover (slider, presets, Fit,
	 * minimap toggle) and auto-layout. Floating over the pane (bottom-left).
	 */
	import { t } from '$lib/i18n.svelte';

	interface Props {
		zoom: number;
		panMode: 'select' | 'hand';
		minimap: boolean;
		tidying: boolean;
		nodeCount: number;
		onPanMode: (mode: 'select' | 'hand') => void;
		onZoom: (zoom: number) => void;
		onZoomStep: (dir: 1 | -1) => void;
		onFit: () => void;
		onTidy: () => void;
		onToggleMinimap: () => void;
	}

	let {
		zoom,
		panMode,
		minimap,
		tidying,
		nodeCount,
		onPanMode,
		onZoom,
		onZoomStep,
		onFit,
		onTidy,
		onToggleMinimap,
	}: Props = $props();

	let zoomOpen = $state(false);
	const MIN_ZOOM = 0.05;
	const MAX_ZOOM = 4;
	const pct = $derived(Math.round(zoom * 100));
	const presets = [50, 75, 100, 150, 200];
</script>

<div class="cv-bottombar" role="toolbar" aria-label={t('canvas.bottomBar')} data-testid="canvas-bottom-bar">
	<div class="cv-bb-group">
		<button
			type="button"
			class:active={panMode === 'select'}
			title={t('canvas.toolSelect')}
			aria-label={t('canvas.toolSelect')}
			onclick={() => onPanMode('select')}>▣</button
		>
		<button
			type="button"
			class:active={panMode === 'hand'}
			title={t('canvas.toolHand')}
			aria-label={t('canvas.toolHand')}
			onclick={() => onPanMode('hand')}>✥</button
		>
	</div>
	<span class="cv-bb-sep"></span>
	<div class="cv-bb-group">
		<button type="button" title={t('canvas.zoomOut')} aria-label={t('canvas.zoomOut')} onclick={() => onZoomStep(-1)}>−</button>
		<button type="button" class="cv-bb-zoom" title={t('canvas.zoomMenu')} onclick={() => (zoomOpen = !zoomOpen)}>
			{pct}%
		</button>
		<button type="button" title={t('canvas.zoomIn')} aria-label={t('canvas.zoomIn')} onclick={() => onZoomStep(1)}>+</button>
	</div>
	<button type="button" class="cv-bb-text" onclick={onFit}>{t('canvas.fitView')}</button>
	<span class="cv-bb-sep"></span>
	<button
		type="button"
		class="cv-bb-text"
		disabled={tidying || nodeCount === 0}
		onclick={onTidy}
		title={t('canvas.tidyTitle')}
	>
		{t('canvas.tidy')}
	</button>

	{#if zoomOpen}
		<div class="cv-zoom-pop">
			<div class="cv-zoom-row">
				<span>{t('canvas.zoom')}</span>
				<span class="cv-zoom-val">{pct}%</span>
			</div>
			<input
				class="cv-zoom-slider"
				type="range"
				min={Math.log(MIN_ZOOM)}
				max={Math.log(MAX_ZOOM)}
				step="0.01"
				value={Math.log(zoom)}
				oninput={(e) => onZoom(Math.exp(Number(e.currentTarget.value)))}
			/>
			<div class="cv-zoom-presets">
				{#each presets as preset (preset)}
					<button type="button" onclick={() => onZoom(preset / 100)}>{preset}%</button>
				{/each}
			</div>
			<div class="cv-zoom-presets">
				<button type="button" onclick={() => onFit()}>{t('canvas.fitView')}</button>
				<button type="button" class:active={minimap} onclick={onToggleMinimap}>
					{minimap ? t('canvas.hideMinimap') : t('canvas.showMinimap')}
				</button>
			</div>
		</div>
	{/if}
</div>

<style>
	.cv-bottombar {
		position: absolute;
		left: 62px;
		bottom: 12px;
		z-index: 20;
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 4px 6px;
		background: color-mix(in srgb, var(--bg-elevated) 92%, transparent);
		border: 1px solid var(--border);
		border-radius: 12px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
		font-size: 12px;
		color: var(--text-primary);
	}
	.cv-bb-group {
		display: inline-flex;
		align-items: center;
		gap: 2px;
	}
	.cv-bb-sep {
		width: 1px;
		height: 16px;
		background: var(--border);
		margin: 0 3px;
	}
	button {
		height: 26px;
		min-width: 26px;
		padding: 0 6px;
		border: 0;
		border-radius: 7px;
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 12px;
		cursor: pointer;
	}
	button:hover:not(:disabled) {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	button.active {
		background: color-mix(in srgb, var(--accent) 30%, var(--bg-surface));
		color: var(--text-primary);
	}
	button:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.cv-bb-zoom {
		min-width: 46px;
		font-variant-numeric: tabular-nums;
	}
	.cv-bb-text {
		padding: 0 9px;
		font-weight: 600;
		font-size: 11.5px;
	}
	.cv-zoom-pop {
		position: absolute;
		left: 0;
		bottom: 42px;
		width: 220px;
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 12px;
		box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45);
	}
	.cv-zoom-row {
		display: flex;
		justify-content: space-between;
		color: var(--text-secondary);
		font-size: 11.5px;
	}
	.cv-zoom-val {
		font-variant-numeric: tabular-nums;
		color: var(--text-primary);
	}
	.cv-zoom-slider {
		width: 100%;
		accent-color: var(--accent);
	}
	.cv-zoom-presets {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.cv-zoom-presets button {
		border: 1px solid var(--border);
	}
</style>
