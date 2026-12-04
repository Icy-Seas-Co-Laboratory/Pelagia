import { mount } from 'svelte';
import ScientificImageViewerHarness from './ScientificImageViewerHarness.svelte';

document.body.replaceChildren();
mount(ScientificImageViewerHarness, { target: document.body });
