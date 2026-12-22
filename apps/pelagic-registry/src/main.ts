import { mount } from 'svelte';
import App from './App.svelte';
import './styles.css';

const target = document.getElementById('app');
if (!target) throw new Error('Pelagic Registry could not find its application root.');

mount(App, { target });
