import {createContext} from 'react';
import type {DisplayTarget} from './mcp.ts';

// A link can seed a view only when the operator opens it in this tab.
export const Display=createContext<DisplayTarget|undefined>(undefined);
