import {createContext} from 'react';

export const GitHistory = createContext<[boolean, (value: boolean) => void]>([false, () => {}]);
