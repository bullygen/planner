/* Прямое открытие рабочего пространства и переключение password controls. */
const G = imports.gi.GLib, B = imports.byteArray;
const packageRoot = G.getenv('APS_TEST_PACKAGE_ROOT') || 'src/mission_planner';
const read = path => B.toString(G.file_get_contents(packageRoot + '/' + path)[1]);
const source = read('ui/app.js');
new Function(source);
const elements = new Map();
const $ = id => {
    if (!elements.has(id)) elements.set(id, {hidden: false, children: [],
        replaceChildren(){this.children=[];}, append(item){this.children.push(item);}});
    return elements.get(id);
};
const state = {}, roleNames = {admin:'Администратор'}, operations = {}, extensionHost = {};
const api = async path => ({tasks:{}, examples:{}});
const extensions = {load:async()=>{},mapping:()=>({})};
const refreshResourceSettings = async()=>{}, refreshProjects = async()=>{}, refreshJobs = async()=>{};
const node = (tag,text) => ({tag,text});
const signedIn = eval('(' + source.split('\n').find(line => line.startsWith('async function signedIn(')) + ')');
function check(value,message){if(!value)throw Error(message);}
async function main(){
    await signedIn({auth_required:false,user:{username:'open-access',role:'admin'},csrf_token:'literal'});
    check($('login').hidden && !$('workspace').hidden,'Workspace opens without login');
    check($('logout').hidden && $('password-settings').hidden && $('admin-tab').hidden,'No password/account controls');
    check(state.csrf==='literal' && state.user.role==='admin','Mutation token and resource administration retained');
    await signedIn({auth_required:true,user:{username:'admin',role:'admin'},csrf_token:'other'});
    check(!$('logout').hidden && !$('password-settings').hidden && !$('admin-tab').hidden,'Password mode restores controls');
    check(read('ui/index.html').includes('id="login" class="login-shell" hidden'),'No login flash before session request');
    print('open access UI: passed');
}
main().catch(error=>{printerr(error.stack);imports.system.exit(1);});
