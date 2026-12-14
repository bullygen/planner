import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {clientSettings} from '../../../src/app/web/src/knowledge/mcp.ts';

test('External clients connect to the visible LAN host without any browser cookies', () => {
  const origin='http://192.0.2.1:8080';
  Object.assign(globalThis, {window:{location:{origin}}});
  try {
    for(const app of ['Codex','Claude Code'] as const)for(const shell of ['bash','powershell']) {
      const {command,probe}=clientSettings(app,shell);
      assert.ok(command.includes(origin+'/mcp/'));
      assert.ok(probe.includes(origin+'/mcp/'));
      assert.ok(!probe.includes('TOKEN'));
    }
    const {command}=clientSettings('Claude Code','bash');
    const result=spawnSync('/bin/bash',['-c',command.replace('aps claude ', 'aps aps-test-claude-missing ')],
      {input:'',encoding:'utf8',env:{PATH:'/bin'}});
    assert.equal(result.status,127);
    assert.match(result.stderr,/claude/);
    assert.ok(clientSettings('Codex','bash').command.includes('/usr/lib/chatgpt/resources/codex'));
  } finally {Reflect.deleteProperty(globalThis,'window');}
});
