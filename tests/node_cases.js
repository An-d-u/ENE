// 프로세스 시작 비용만 공유한다. 지역 변수, DOM과 타이머는 요청마다 새로 만든다.
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const vm = require('node:vm');

async function main() {
    const input = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
    for await (const line of input) {
        const timers = new Set();
        let reply;
        try {
            const {script, source, options} = JSON.parse(line);
            const context = {
                require, __dirname, console, URL, Buffer, AbortController, structuredClone, clearTimeout,
                caseSource: source, caseOptions: options,
                setTimeout(callback, delay, ...args) {
                    const timer = setTimeout(callback, delay, ...args);
                    timers.add(timer);
                    return timer;
                }
            };
            const code = script ?? fs.readFileSync(path.join(__dirname, 'chat_dom_harness.js'), 'utf8');
            const value = await vm.runInNewContext(code, context);
            reply = {value: value ?? null};
        } catch (error) {
            reply = {error: error.stack || String(error)};
        } finally {
            for (const timer of timers) clearTimeout(timer);
        }
        process.stdout.write('ENE_CASE ' + JSON.stringify(reply) + '\n');
    }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
