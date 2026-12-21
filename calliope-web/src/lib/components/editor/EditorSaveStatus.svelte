<!--
	Ported from nexu-io/opentv web/src/components/workbenches/videoeditor/EditorSaveStatus.tsx (Apache-2.0).
-->
<script lang="ts">
	/**
	 * The autosave pill in the workbench header: spinner + "Saving…" while the
	 * save queue is in flight, check + "Saved" when synced, and "Save failed"
	 * plus a Retry button when a write exhausted its retries. opentv's recovery
	 * ConfirmDialog is not ported — it was tied to that app's modal-close flow;
	 * Calliope's editor has no closing gate, so the Retry button is the whole
	 * recovery surface.
	 */
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import type { EditorStore } from '$lib/editor/editorStore.svelte';
	import { t } from '$lib/i18n.svelte';

	interface Props {
		editor: EditorStore;
	}

	let { editor }: Props = $props();

	const saving = $derived(editor.saveStatus === 'syncing');
</script>

{#if editor.saveStatus === 'error'}
	<span role="status" class="otv-ve-save-pill" data-saving="false">
		<Icon name="alert" size={12} />
		{t('editor.save.failed')}
	</span>
	<Button variant="secondary" size="sm" onclick={() => editor.retrySave()}>
		{t('editor.save.retry')}
	</Button>
{:else}
	<span role="status" class="otv-ve-save-pill" data-saving={saving}>
		{#if saving}
			<span class="ve-save-spin" aria-hidden="true"></span>
		{:else}
			<Icon name="check" size={12} />
		{/if}
		{saving ? t('editor.save.saving') : t('editor.save.saved')}
	</span>
{/if}

<style>
	/* open-design-ui's Loader + `otv-spin` replacement (the ported stylesheet
	   ships no spinner rule of its own). */
	.ve-save-spin {
		width: 12px;
		height: 12px;
		border-radius: 50%;
		border: 1.5px solid color-mix(in srgb, currentColor 30%, transparent);
		border-top-color: currentColor;
		animation: ve-save-rotate 0.8s linear infinite;
		flex-shrink: 0;
	}

	@keyframes ve-save-rotate {
		to {
			transform: rotate(360deg);
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.ve-save-spin {
			animation: none;
		}
	}
</style>
