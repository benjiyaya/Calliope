<script lang="ts">
	/**
	 * Hover toolbar for a canvas card: preview, run, duplicate, delete.
	 * Rendered inside NodeFrame above the card; `nodrag nopan` keeps pointer
	 * events from starting a node drag.
	 */
	import { t } from '$lib/i18n.svelte';

	interface Props {
		onOpen?: () => void;
		onRun?: () => void;
		runDisabled?: boolean;
		onDuplicate?: () => void;
		onDelete?: () => void;
	}

	let { onOpen, onRun, runDisabled = false, onDuplicate, onDelete }: Props = $props();

	function stop(e: Event) {
		e.stopPropagation();
	}
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<div class="cv-node-actions nodrag nopan" role="group" aria-label={t('canvas.nodeActions')} onpointerdown={stop} onclick={stop} onkeydown={stop}>
	{#if onOpen}
		<button type="button" title={t('canvas.expandPreview')} aria-label={t('canvas.expandPreview')} onclick={onOpen}
			><svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"
				><circle cx="7" cy="7" r="4.5" /><path d="M10.5 10.5L14 14M5 7h4M7 5v4" /></svg
			></button
		>
	{/if}
	{#if onRun}
		<button
			type="button"
			title={runDisabled ? t('canvas.running') : t('canvas.runNode')}
			aria-label={t('canvas.runNode')}
			disabled={runDisabled}
			onclick={() => onRun?.()}
			><svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M4 2.5l9 5.5-9 5.5z" /></svg
			></button
		>
	{/if}
	{#if onDuplicate}
		<button type="button" title={t('canvas.duplicateNode')} aria-label={t('canvas.duplicateNode')} onclick={() => onDuplicate?.()}
			><svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"
				><rect x="5.5" y="5.5" width="8" height="8" rx="1.5" /><path d="M10.5 5.5V4A1.5 1.5 0 009 2.5H4A1.5 1.5 0 002.5 4v5A1.5 1.5 0 004 10.5h1.5" /></svg
			></button
		>
	{/if}
	{#if onDelete}
		<button type="button" class="danger" title={t('canvas.deleteNode')} aria-label={t('canvas.deleteNode')} onclick={() => onDelete?.()}
			><svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"
				><path d="M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5M6.5 7v4M9.5 7v4" /></svg
			></button
		>
	{/if}
</div>
