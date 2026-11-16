/* Штатное расширение сохраняет графики antennaarray, не загружая научные массивы. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const source=B.toString(G.file_get_contents('src/mission_planner/plugins/experiment/antenna/ui/antenna.js')[1]);
function check(x,message){if(!x)throw new Error(message);}
const install=new Function(source.replace('export function install','function install')+';return install;')();
const view=install({bind:()=>{}});
for(const kind of ['eop_information','eop_fisher','antenna_progress','antenna_sources','antenna_scan_counts','antenna_time','antenna_retention','eop_errors'])check(view.plots[kind],'Missing plot '+kind);
check(view.defaultPlot({type:'EnsembleResult',summary:{inference:{error_distributions:{schema:'eop-error-ecdf-1.0',parameters:{},payload_refs:{parameters:{path:'separate'}}}}}})==='eop_errors','Archived distribution without loading samples');
check(view.defaultPlot({type:'ScienceEvaluation',inference:{information_accumulation:{curve:[{time_s:0}],thresholds:{}}}})==='eop_information','Absolute sigma without target thresholds');
print('Antenna plots GUI: PASS');
