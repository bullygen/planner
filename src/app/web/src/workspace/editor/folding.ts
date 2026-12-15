import {python} from '@codemirror/lang-python';
import {json} from '@codemirror/lang-json';
import {countColumn, EditorState} from '@codemirror/state';
import {foldable, foldEffect, foldService, unfoldAll} from '@codemirror/language';
import {keymap, type Command} from '@codemirror/view';

const opening:Record<string,string>={')':'(', ']':'[', '}':'{'};

function indent(text:string, tabSize:number) {
  return countColumn(text.match(/^[ \t]*/)![0],tabSize);
}

// The Python parser handles statements, but not every call and unfinished data literal.
// Stop before a sibling even when its visual indent uses spaces instead of tabs.
function indented(state:EditorState, start:number, end:number) {
  const {doc,tabSize}=state, line=doc.lineAt(start);
  if (line.number===doc.lines || !line.text.trim() || line.to!==end) return null;
  const level=indent(line.text,tabSize);
  const comment=(text:string)=>text.trimStart().startsWith('#') && indent(text,tabSize)===level;
  if(comment(line.text)){
    if(line.number>1 && comment(doc.line(line.number-1).text))return null;
    let last=line.number;
    for(const text of doc.iterLines(last+1)){
      if(!comment(text))break;
      last++;
    }
    return last>line.number ? {from:end,to:doc.line(last).to} : null;
  }
  let to=end, at=end+1;
  for (const text of doc.iterLines(line.number+1)) {
    if (text.trim()) {
      if (indent(text,tabSize)<=level) {
        const closing=text.trimStart()[0];
        if (to>end && opening[closing] && line.text.trimEnd().endsWith(opening[closing]))
          to=at+text.indexOf(closing);
        break;
      }
      to=at+text.length;
    }
    at+=text.length+1;
  }
  return to>end ? {from:end,to} : null;
}

export function sameIndent(state:EditorState) {
  const {doc,tabSize}=state, current=doc.lineAt(state.selection.main.head);
  const level=indent(current.text,tabSize), ranges=[];
  for (let i=1;i<=doc.lines;i++) {
    const line=doc.line(i);
    if (!line.text.trim() || indent(line.text,tabSize)!==level) continue;
    const block=foldable(state,line.from,line.to);
    if (block) {ranges.push(block);i=doc.lineAt(block.to).number;}
  }
  return ranges;
}

export const foldLevel:Command=view=>{
  const ranges=sameIndent(view.state);
  if (!ranges.length) return false;
  unfoldAll(view);
  view.dispatch({effects:ranges.map(range=>foldEffect.of(range))});
  return true;
};

export function fileLanguage(path:string) {
  const language=path.endsWith('.py') ? python() : path.endsWith('.json') ? json() : null;
  return language ? [language, foldService.of(indented), keymap.of([{key:'Ctrl-Alt-,',run:foldLevel}]),
    EditorState.phrases.of({'Fold line':'Свернуть блок','Unfold line':'Развернуть блок',
      'folded code':'Свёрнутый блок','unfold':'Развернуть блок'})] : [];
}
