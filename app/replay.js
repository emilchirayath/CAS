// Re-evaluate recorded policy transitions without starting the server.
const fs = require('node:fs');
const policy = require('../web_dashboard/safety.js');
const report = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
if (!Array.isArray(report.incidents)) throw new Error('Expected a CAS JSON report with incidents');
let changed = 0;
for (const {replay, alert, state} of report.incidents) {
  const result = policy.evaluate(replay);
  const match = result.events.some(e => e.state === state &&
    e.alert.alert_id === alert.alert_id && e.alert.alert_type === alert.alert_type &&
    e.alert.severity === alert.severity && Math.abs(e.alert.ttc_seconds-alert.ttc_seconds)<1e-6);
  if (!match) changed++;
  console.log(replay.now, alert.vehicle_id, state, alert.alert_type, match?'matched':'changed');
}
console.log(report.incidents.length, 'transitions,', changed, 'changed');
if (changed) process.exitCode=1;
