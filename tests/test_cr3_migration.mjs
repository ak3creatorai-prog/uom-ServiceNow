// Run with PGlite in a scratch Node project; pass offline SQL through 0003,
// 0003:0004, 0004:0005, 0005:0006 and 0006:0005.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const [base,foundation,assessment,up,down]=process.argv.slice(2).map(f=>readFileSync(f,'utf8'));
const pg=new PGlite();
const run=s=>pg.exec(s);
const scalar=async s=>Object.values((await pg.query(s)).rows[0])[0];
const count=()=>scalar("SELECT count(*) FROM information_schema.tables WHERE table_schema='ims' AND table_type='BASE TABLE'");
const id=n=>'00000000-0000-0000-0000-'+String(n).padStart(12,'0');
const [u,v,t,c,e,x,cycle,decision]=[1,2,3,4,5,6,7,8].map(id);
try {
  await run("CREATE ROLE anon; CREATE ROLE authenticated;");
  await run(base); await run(foundation); await run(assessment);
  assert.equal(Number(await count()),31);
  await run(`INSERT INTO ims.app_users (id,username,email,display_name,role,is_active,activation_status,created_at,updated_at) VALUES ('${u}','test','test@example.test','Test','ADMIN',true,'ACTIVE',now(),now()),('${v}','other','other@example.test','Other','AGENT',true,'ACTIVE',now(),now());
  INSERT INTO ims.teams (id,name,is_active,created_at) VALUES ('${t}','Team',true,now());
  INSERT INTO ims.ticket_categories (id,ticket_type,name,is_active) VALUES ('${c}','CHANGE_REQUEST','Change',true);
  INSERT INTO ims.change_environments (id,name,is_active,created_by,updated_by,created_at,updated_at) VALUES ('${e}','Prod',true,'${u}','${u}',now(),now());
  INSERT INTO ims.tickets (id,ticket_number,ticket_type,title,description,status,priority_code,category_id,owning_team_id,created_by,created_at,updated_at,version) VALUES ('${x}','CHG-000001','CHANGE_REQUEST','Test','Test','ASSESSMENT','MEDIUM','${c}','${t}','${u}',now(),now(),1);
  INSERT INTO ims.change_details (ticket_id,ticket_type,change_type,environment_id,created_at,updated_at) VALUES ('${x}','CHANGE_REQUEST','NORMAL','${e}',now(),now());`);
  await run(up); assert.equal(Number(await count()),33);
  assert.equal(await scalar('SELECT version_num FROM alembic_version'),'0006_change_approvals');
  assert.equal(Number(await scalar('SELECT count(*) FROM ims.change_details')),1);
  assert.equal(await scalar("SELECT has_table_privilege('anon','ims.change_approval_cycles','SELECT')"),false);
  assert.equal(await scalar("SELECT has_table_privilege('authenticated','ims.change_approval_decisions','INSERT')"),false);
  await run(down); assert.equal(Number(await count()),31);
  await run(up); assert.equal(Number(await count()),33);
  const addCycle=(key,n)=>`INSERT INTO ims.change_approval_cycles (id,ticket_id,cycle_number,state,submitted_by,submitted_at,submitted_snapshot) VALUES ('${key}','${x}',${n},'PENDING_TECHNICAL','${u}',now(),'{}')`;
  await run(addCycle(cycle,1)); await assert.rejects(run(addCycle(id(9),2)),/unique/);
  const addDecision=(key,stage,actor,comment='Approved')=>`INSERT INTO ims.change_approval_decisions (id,cycle_id,stage,decision,approver_id,approver_name,comments,decided_at,snapshot) VALUES ('${key}','${cycle}','${stage}','APPROVED','${actor}','Test','${comment}',now(),'{}')`;
  await run(addDecision(decision,'TECHNICAL',u));
  await assert.rejects(run(addDecision(id(10),'BUSINESS',u)),/unique/);
  await assert.rejects(run(addDecision(id(10),'TECHNICAL',v)),/unique/);
  await assert.rejects(run(addDecision(id(10),'BUSINESS',v,' ')),/check constraint/);
  await run(addDecision(id(10),'BUSINESS',v));
  await assert.rejects(run(down),/Change approval history exists/); await run('ROLLBACK');
  assert.equal(Number(await count()),33);
  console.log('PASS PostgreSQL migration, existing assessment preservation, privileges, independent decisions, current cycle uniqueness, downgrade protection');
} finally { await pg.close(); }
