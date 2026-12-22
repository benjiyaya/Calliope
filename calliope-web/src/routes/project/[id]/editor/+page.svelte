<script lang="ts">
	/**
	 * Video editor route (the Project Timeline). Keyed on the project id so a
	 * same-route navigation (/project/1/editor → /project/2/editor) rebuilds
	 * the editor store and every query — the same rule the canvas layout uses.
	 */
	import EditorSession from './EditorSession.svelte';

	interface Props {
		data: { id: string };
	}

	let { data }: Props = $props();
</script>

<svelte:head>
	<title>Video Editor · Calliope</title>
</svelte:head>

{#key data.id}
	<EditorSession projectId={Number(data.id)} />
{/key}
