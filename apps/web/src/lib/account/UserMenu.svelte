<script lang="ts">
	import { appPath } from '#lib/app-path';
	import { goto } from '$app/navigation';
	import { getWorkspace, type TextSize, type Theme } from '#lib/workspace.svelte';
	import { openHelp } from '../help/topics';

	const workspace = getWorkspace();
	let menuButton = $state<HTMLButtonElement>();
	let menu = $state<HTMLElement>();
	let preferences = $state<HTMLDialogElement>();
	let loggingOut = $state(false);
	let menuPosition = $state({ left: 12, top: 12, width: 244, height: 300 });
	const menuId = 'user-menu';

	const userLabel = $derived(workspace.user?.display_name?.trim() || workspace.user?.username || 'Account');
	const initials = $derived(userLabel
		.split(/\s+/)
		.filter(Boolean)
		.slice(0, 2)
		.map((part: string) => part[0]?.toUpperCase())
		.join('') || 'A');
	const canAdministrate = $derived(workspace.canAdminSystem || workspace.canManageProject);

	function positionMenu(event: ToggleEvent): void {
		if (event.newState !== 'open' || !menuButton) return;
		const bounds = menuButton.getBoundingClientRect();
		const width = Math.min(244, window.innerWidth - 24);
		const top = Math.max(12, Math.min(bounds.bottom + 4, window.innerHeight - 250));
		menuPosition = {
			left: Math.max(12, Math.min(bounds.right - width, window.innerWidth - width - 12)),
			top,
			width,
			height: window.innerHeight - top - 12,
		};
	}

	function openPreferences(): void {
		menu?.hidePopover();
		preferences?.showModal();
	}

	function closeMenu(): void {
		menu?.hidePopover();
	}

	function returnToMenuButton(): void {
		// A queued native close event must not steal focus after the user has moved on.
		const active = document.activeElement;
		if (!active || active === document.body || preferences?.contains(active)) menuButton?.focus();
	}

	async function logout(): Promise<void> {
		loggingOut = true;
		try {
			await workspace.logout();
			await goto(appPath('/'));
		} finally {
			loggingOut = false;
		}
	}
</script>

<div class="user-menu">
	<button bind:this={menuButton} class="user-badge" type="button" popovertarget={menuId} aria-label="User menu" title={userLabel}>
		<span class="user-initials" aria-hidden="true">{initials}</span>
	</button>
	<div bind:this={menu} id={menuId} class="user-menu-popup" popover="auto" onbeforetoggle={positionMenu}
		style:left={`${menuPosition.left}px`} style:top={`${menuPosition.top}px`} style:width={`${menuPosition.width}px`} style:max-height={`${menuPosition.height}px`}>
		<p class="signed-in-as">Signed in as <strong>{userLabel}</strong></p>
		<button type="button" class="menu-item" onclick={openPreferences}>Preferences</button>
		<button type="button" class="menu-item" onclick={() => { closeMenu(); openHelp('getting-started', menuButton); }}>Help &amp; guides</button>
		<a class="menu-item" href={appPath('/search')} onclick={closeMenu}>Find by UUID</a>
		{#if canAdministrate}<a class="menu-item" href={appPath('/administration')} onclick={closeMenu}>Administration</a>{/if}
		<a class="menu-item" href={appPath('/?projects=choose')} onclick={closeMenu}>Projects</a>
		{#if workspace.canCreateProject}<a class="menu-item" href={appPath('/?create=project')} onclick={closeMenu}>New project</a>{/if}
		<hr />
		<button type="button" class="menu-item" disabled={loggingOut} onclick={logout}>{loggingOut ? 'Logging out…' : 'Log out'}</button>
	</div>
</div>

<dialog bind:this={preferences} class="preferences-dialog" aria-labelledby="preferences-title" onclose={returnToMenuButton}>
	<form method="dialog">
		<div class="preferences-heading"><div><p class="eyebrow">Personal workspace</p><h2 id="preferences-title">Preferences</h2></div><button class="quiet close" type="submit" aria-label="Close preferences">Close</button></div>
		<label>Color theme
			<select aria-label="Color theme" value={workspace.theme} onchange={(event) => workspace.setTheme((event.currentTarget as HTMLSelectElement).value as Theme)}>
				<option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option>
			</select>
		</label>
		<label>Text size
			<select aria-label="Text size" value={workspace.textSize} onchange={(event) => workspace.setTextSize((event.currentTarget as HTMLSelectElement).value as TextSize)}>
				<option value="small">Small</option><option value="medium">Medium</option><option value="large">Large</option>
			</select>
		</label>
		<label class="invert-setting"><input type="checkbox" checked={workspace.invertImages} onchange={(event) => workspace.setImageInversion(event.currentTarget.checked)} /><span>Invert images<small>Display-only. Binary masks keep white foreground; source imagery and scientific records are unchanged.</small></span></label>
	</form>
</dialog>

<style>
	.user-menu { display: contents; }
	.user-badge { display: inline-flex; align-items: center; min-width: 0; min-height: var(--wb-control-compact); padding: .18rem .22rem; border-color: var(--wb-divider-strong); background: var(--wb-surface-raised); color: var(--wb-text); }
	.user-initials { display: grid; width: 1.55rem; height: 1.55rem; place-items: center; border-radius: 50%; background: var(--wb-accent-soft); color: var(--wb-accent-strong); font-size: var(--wb-font-caption); font-weight: 800; }
	.user-menu-popup { position: fixed; inset: auto; margin: 0; overflow: auto; padding: .4rem; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius-overlay); background: var(--wb-surface-raised); color: var(--wb-text); box-shadow: 0 .3rem .9rem rgb(16 35 40 / .18); }
	.signed-in-as { margin: .2rem .3rem .45rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); overflow-wrap: anywhere; }
	.signed-in-as strong { color: var(--wb-text); }
	.menu-item { display: block; width: 100%; min-height: var(--wb-control-compact); padding: .35rem .45rem; border: 0; border-radius: var(--wb-radius-control); background: transparent; color: var(--wb-text); font-size: var(--wb-font-small); font-weight: 650; text-align: left; text-decoration: none; }
	.menu-item:hover { background: var(--wb-surface-subtle); color: var(--wb-accent-strong); }
	hr { margin: .35rem 0; border: 0; border-top: 1px solid var(--wb-divider); }
	.preferences-dialog { width: min(100% - 2rem, 27rem); padding: 0; border: 1px solid var(--wb-divider-strong); border-radius: var(--wb-radius-overlay); background: var(--wb-surface-raised); color: var(--wb-text); box-shadow: 0 1rem 3rem rgb(16 35 40 / .3); }
	.preferences-dialog::backdrop { background: rgb(12 25 29 / .45); }
	.preferences-dialog form { display: grid; gap: 1rem; margin: 0; padding: 1rem; }
	.preferences-heading { display: flex; align-items: start; justify-content: space-between; gap: .75rem; }
	.preferences-heading .eyebrow { margin: 0; }
	h2 { margin: .2rem 0 0; font-size: 1.2rem; }
	.close { min-height: var(--wb-control-compact); padding: .2rem .35rem; color: var(--wb-text-secondary); }
	.invert-setting { display: flex; align-items: flex-start; gap: .55rem; }
	.invert-setting input { flex: 0 0 auto; width: 1rem; height: 1rem; min-height: auto; margin: .18rem 0 0; padding: 0; accent-color: var(--wb-accent-strong); }
	.invert-setting small { display: block; margin-top: .2rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 400; line-height: var(--wb-line-reading); }
</style>
