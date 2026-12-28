'use strict';
const safety = require('../web_dashboard/safety.js');
require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
  try {
    process.stdout.write(JSON.stringify(safety.evaluate(JSON.parse(line)))+'\n');
  } catch(error) {
    process.stdout.write(JSON.stringify({error:error.message})+'\n');
  }
});
