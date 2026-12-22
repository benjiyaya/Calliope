<script lang="ts">
	/**
	 * Multi-select action bar (2+ selected cards): align left / top / center
	 * vertically / distribute horizontally, run selected, duplicate, delete,
	 * clear selection. Ported behavior from opentv's `MultiSelectBar.tsx`.
	 */
	import { t } from '$lib/i18n.svelte';
	import type { AlignMode } from './layout';

	interface Props {
		count: number;
		onAlign: (mode: AlignMode) => void;
		onRunSelected: () => void;
		onDuplicateSelected: () => void;
		onDeleteSelected: () => void;
		onClearSelection: () => void;
	}

	let {
		count,
		onAlign,
		onRunSelected,
		onDuplicateSelected,
		onDeleteSelected,
		onClearSelection,
	}: Props = $props();
</script>

{#if count > 1}
	<div class="cv-multiselect" role="toolbar" aria-label={t('canvas.multiSelectBar')} data-testid="canvas-multiselect">
		<span class="cv-multiselect-count">{t('canvas.selectedCount', { n: count })}</span>
		<span class="cv-multiselect-sep"></span>
		<button type="button" title={t('canvas.alignLeft')} aria-label={t('canvas.alignLeft')} onclick={() => onAlign('left')}>⇤</button>
		<button type="button" title={t('canvas.alignTop')} aria-label={t('canvas.alignTop')} onclick={() => onAlign('top')}>⤒</button>
		<button type="button" title={t('canvas.alignCenterY')} aria-label={t('canvas.alignCenterY')} onclick={() => onAlign('center-y')}>↕</button>
		<button type="button" title={t('canvas.distributeX')} aria-label={t('canvas.distributeX')} onclick={() => onAlign('distribute-x')}>⇹</button>
		<span class="cv-multiselect-sep"></span>
		<button type="button" class="cv-multiselect-primary" onclick={onRunSelected}>{t('canvas.runSelected')}</button>
		<button type="button" title={t('canvas.duplicateSelected')} aria-label={t('canvas.duplicateSelected')} onclick={onDuplicateSelected}>⧉</button>
		<button type="button" class="danger" title={t('canvas.deleteSelected')} aria-label={t('canvas.deleteSelected')} onclick={onDeleteSelected}>🗑</button>
		<span class="cv-multiselect-sep"></span>
		<button type="button" title={t('canvas.clearSelection')} aria-label={t('canvas.clearSelection')} onclick={onClearSelection}>×</button>
	</div>
{/if}

<style>
	.cv-multiselect {
		position: absolute;
		left: 50%;
		bottom: 76px;
		transform: translateX(-50%);
		z-index: 22;
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 5px 8px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 12px;
		box-shadow: 0 12px 32px rgba(0, 0, 0, 0.4);
		color: var(--text-primary);
		font-size: 12px;
		white-space: nowrap;
	}
	.cv-multiselect-count {
		font-weight: 600;
		color: var(--text-secondary);
		padding: 0 4px;
	}
	.cv-multiselect-sep {
		width: 1px;
		height: 16px;
		background: var(--border);
		margin: 0 2px;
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
		font-size: 12.5px;
		cursor: pointer;
	}
	button:hover:not(:disabled) {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	button:disabled {
		opacity: 0.45;
		cursor: default;
	}
	button.cv-multiselect-primary {
		padding: 0 10px;
		background: var(--accent);
		color: #fff;
		font-weight: 600;
		font-size: 11.5px;
	}
	button.danger:hover {
		color: #e5697a;
	}
</style>
