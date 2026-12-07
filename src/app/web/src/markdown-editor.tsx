import { useEffect, useRef, useState } from 'react';
import { Crepe, CrepeFeature } from '@milkdown/crepe';
import { serializerCtx } from '@milkdown/kit/core';
import { Plugin } from '@milkdown/kit/prose/state';
import { $prose } from '@milkdown/kit/utils';
import '@milkdown/crepe/theme/common/style.css';
import '@milkdown/crepe/theme/classic.css';

export default function MarkdownEditor({ initial, onChange }: { initial: string; onChange: (markdown: string) => void }) {
  const root = useRef<HTMLDivElement>(null);
  const callback = useRef(onChange);
  const [error, setError] = useState('');
  useEffect(() => { callback.current = onChange; }, [onChange]);
  useEffect(() => {
    if (!root.current) return;
    let stopped = false;
    const crepe = new Crepe({ root: root.current, defaultValue: initial,
      features: { [CrepeFeature.AI]: false, [CrepeFeature.ImageBlock]: false, [CrepeFeature.CodeMirror]: false,
        [CrepeFeature.Latex]: false, [CrepeFeature.TopBar]: false } });
    // A save immediately after typing must see the transaction that changed the document.
    crepe.editor.use($prose(ctx => new Plugin({
      view: () => ({
        update(view, previous) {
          if (!stopped && !view.state.doc.eq(previous.doc)) {
            callback.current(ctx.get(serializerCtx)(view.state.doc));
          }
        },
      }),
    })));
    const created = crepe.create().then(() => {
      if (stopped) return;
      const editor = root.current?.querySelector('[contenteditable="true"]');
      editor?.setAttribute('role', 'textbox'); editor?.setAttribute('aria-label', 'Текст статьи');
    }).catch(reason => { if (!stopped) setError(String(reason)); });
    return () => { stopped = true; void created.then(() => crepe.destroy()); };
  }, [initial]);
  return <div className="markdown-editor"><div ref={root} />{error && <p role="alert">{error}</p>}</div>;
}
