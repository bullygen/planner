import {createContext,useContext,useEffect,useRef,useState} from 'react';
import {MiniMap,SelectionMode,useNodesState,type Node,type Edge,type ReactFlowProps,type OnConnectStartParams} from '@xyflow/react';
import Map from 'lucide-react/icons/map';
import AlignStartVertical from 'lucide-react/icons/align-start-vertical';
import AlignStartHorizontal from 'lucide-react/icons/align-start-horizontal';
import AlignHorizontalSpaceAround from 'lucide-react/icons/align-horizontal-space-around';
import AlignVerticalSpaceAround from 'lucide-react/icons/align-vertical-space-around';
import type {Positions} from './graph.ts';
import {arrange} from './board-layout.ts';
import './board.css';

type Action='duplicate'|'delete'|'disconnect'|'undo'|'redo'|'palette';
type Menu={x:number;y:number;node?:Node;edge?:Edge;group?:boolean};
type Commands={enabled:boolean;execute:(action:Action,node?:Node,edge?:Edge)=>void};
export const BoardCommands=createContext<Commands>({enabled:false,execute:()=>{}});
type Board={
  graph:{nodes:Node[];edges:Edge[]};focus?:string|null;positions:Positions;move:(value:Positions)=>void;
  compatible:(from:OnConnectStartParams,id:string)=>boolean;
  inspect:(node:Node)=>void;inspectEdge?:(edge:Edge)=>void;clear:()=>void;overview?:boolean;
};

export function useBoard({graph,focus,positions,move,compatible,inspect,inspectEdge,clear,overview}:Board){
  const {enabled,execute}=useContext(BoardCommands);
  const editable=enabled && !overview;
  const [nodes,setNodes,onNodesChange]=useNodesState<Node>(graph.nodes);
  const [edgeId,setEdgeId]=useState<string>();
  const [menu,setMenu]=useState<Menu>();
  const [map,setMap]=useState<boolean>();
  const [from,setFrom]=useState<OnConnectStartParams>();
  const previous=useRef<string|null|undefined>(undefined);
  const selected=nodes.filter(n=>n.selected);
  const edge=graph.edges.find(e=>e.id===edgeId);
  const showMap=map ?? nodes.length>=12;
  useEffect(()=>{
    const changed=previous.current!==focus;
    previous.current=focus;
    setNodes(old=>{
      const ids=new Set(old.filter(n=>n.selected).map(n=>n.id));
      return graph.nodes.map(n=>({...n,selected:changed ? n.id===focus : ids.has(n.id)}));
    });
    if(changed && focus)setEdgeId(undefined);
  },[graph,focus,setNodes]);
  useEffect(()=>{setMenu(undefined);setEdgeId(undefined);},[graph.nodes.length]);
  function act(action:Action,node?:Node,link?:Edge){
    setMenu(undefined);
    setEdgeId(undefined);
    execute(action,node,link);
  }
  useEffect(()=>{
    function key(e:KeyboardEvent){
      if(e.key==='Escape'){setMenu(undefined);setFrom(undefined);}
      if(!editable || e.defaultPrevented || e.isComposing || e.altKey ||
        document.querySelector('dialog[open], [role="dialog"]:not([hidden])') ||
        e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable],.cm-editor'))return;
      if(e.ctrlKey || e.metaKey){
        if(e.code==='KeyZ'){e.preventDefault();act(e.shiftKey?'redo':'undo');}
        if(e.code==='KeyD' && !e.shiftKey && selected.length===1 && !edge){
          e.preventDefault();if(!e.repeat)act('duplicate',selected[0]);
        }
      }else if(!e.shiftKey && !e.repeat && ['Delete','Backspace'].includes(e.key) && (edge || selected.length===1)){
        e.preventDefault();act(edge?'disconnect':'delete',selected[0],edge);
      }
    }
    function dismiss(e:Event){if(!(e.target instanceof Element && e.target.closest('.board-menu')))setMenu(undefined);}
    window.addEventListener('keydown',key);
    window.addEventListener('pointerdown',dismiss,true);
    return ()=>{window.removeEventListener('keydown',key);window.removeEventListener('pointerdown',dismiss,true);};
  });
  function open(e:{clientX:number;clientY:number;preventDefault:()=>void},target:Partial<Menu>){
    e.preventDefault();
    setMenu({x:Math.min(e.clientX,window.innerWidth-246),y:Math.min(e.clientY,window.innerHeight-230),...target});
  }
  function moved(cards:Node[]){
    if(!editable || !cards.length)return;
    move({...positions,...Object.fromEntries(cards.map(n=>[n.id,n.position]))});
  }
  const props:ReactFlowProps<Node>={
    nodes:from ? nodes.map(n=>compatible(from,n.id)?{...n,className:((n.className??'')+' can-connect').trim()}:n):nodes,
    edges:graph.edges.map(e=>({...e,selected:e.id===edgeId})),
    onNodesChange,deleteKeyCode:null,selectionKeyCode:'Shift',multiSelectionKeyCode:['Control','Meta'],
    selectionMode:SelectionMode.Partial,
    onNodeDragStop:(_,node,dragged)=>moved(dragged.length?dragged:[node]),
    onSelectionDragStop:(_,cards)=>moved(cards),
    onNodeClick:(e,node)=>{
      setEdgeId(undefined);
      if(!e.ctrlKey && !e.metaKey && !e.shiftKey)inspect(node);
    },
    onEdgeClick:(_,link)=>{setEdgeId(link.id);inspectEdge?.(link);},
    onPaneClick:()=>{setEdgeId(undefined);clear();},
    onSelectionStart:()=>setEdgeId(undefined),
    onNodeContextMenu:(e,node)=>open(e,{node}),
    onSelectionContextMenu:e=>open(e,{group:true}),
    onEdgeContextMenu:(e,link)=>{setEdgeId(link.id);open(e,{edge:link});},
    onPaneContextMenu:e=>open(e,{}),
    onConnectStart:(_,handle)=>setFrom(handle)
  };
  function align(axis:'x'|'y',distribute=false){
    move({...positions,...arrange(selected,axis,distribute)});
    setMenu(undefined);
  }
  const tools=editable && selected.length>1 && <>
    <button aria-label="Выровнять по левому краю" title="Выровнять по левому краю" onClick={()=>align('x')}><AlignStartVertical/></button>
    <button aria-label="Выровнять по верху" title="Выровнять по верху" onClick={()=>align('y')}><AlignStartHorizontal/></button>
    <button aria-label="Распределить по горизонтали" title="Распределить по горизонтали" onClick={()=>align('x',true)}><AlignHorizontalSpaceAround/></button>
    <button aria-label="Распределить по вертикали" title="Распределить по вертикали" onClick={()=>align('y',true)}><AlignVerticalSpaceAround/></button>
  </>;
  const overlay=<>
    <div className="board-arrange" role="group" aria-label="Управление схемой">
      {tools}
      <button title="Мини-карта" aria-label="Мини-карта" aria-pressed={showMap} onClick={()=>setMap(!showMap)}><Map/></button>
    </div>
    {menu && <div role="menu" className="board-menu" style={{left:menu.x,top:menu.y}} onContextMenu={e=>e.preventDefault()}>
      {menu.node && <button autoFocus role="menuitem" onClick={()=>{setMenu(undefined);inspect(menu.node!);}}>Открыть настройки</button>}
      {editable && (menu.group ? tools : menu.edge ?
        <button role="menuitem" autoFocus onClick={()=>act('disconnect',undefined,menu.edge)}>Удалить связь</button>
        : menu.node ? <>
          <button role="menuitem" onClick={()=>act('duplicate',menu.node)}>Дублировать</button>
          <button role="menuitem" onClick={()=>act('delete',menu.node)}>Удалить блок</button>
        </> : <>
          <button role="menuitem" autoFocus onClick={()=>act('palette')}>Добавить блок</button>
          <button role="menuitem" onClick={()=>act('undo')}>Отменить действие</button>
          <button role="menuitem" onClick={()=>act('redo')}>Повторить действие</button>
        </>)}
      <button role="menuitem" onClick={()=>{setMap(!showMap);setMenu(undefined);}}>{showMap?'Скрыть мини-карту':'Показать мини-карту'}</button>
    </div>}
  </>;
  return {props,overlay,end:()=>setFrom(undefined),map:showMap && <MiniMap position="bottom-left" ariaLabel="Обзор схемы" zoomable pannable
    nodeColor={n=>n.selected?'#12629b':'#7395a9'} maskColor="#d2e2f199" style={{height:104,width:164,marginLeft:58,marginBottom:48}}/>};
}
