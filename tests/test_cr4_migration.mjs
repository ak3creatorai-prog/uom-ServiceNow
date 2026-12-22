// Run in a scratch Node project with PGlite; pass six offline SQL files:
// base through 0003, 0003:0004, 0004:0005, 0005:0006, 0006:0007, 0007:0006.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const [base,foundation,assessment,approval,up,down]=process.argv.slice(2).map(f=>readFileSync(f,'utf8'));
const pg=new PGlite();
const run=s=>pg.exec(s);
const scalar=async s=>Object.values((await pg.query(s)).rows[0])[0];
const count=()=>scalar("SELECT count(*) FROM information_schema.tables WHERE table_schema='ims' AND table_type='BASE TABLE'");
const id=n=>'00000000-0000-0000-0000-'+String(n).padStart(12,'0');
const [u,t,c,e,x,r,a]=[1,2,3,4,5,6,7].map(id);
try {
  await run("CREATE ROLE anon; CREATE ROLE authenticated;");
  for(const sql of [base,foundation,assessment,approval]) await run(sql);
  assert.equal(Number(await count()),33);
  await run(`INSERT INTO ims.app_users (id,username,email,display_name,role,is_active,activation_status,created_at,updated_at) VALUES ('${u}','test','test@example.test','Test','ADMIN',true,'ACTIVE',now(),now());
  INSERT INTO ims.teams (id,name,is_active,created_at) VALUES ('${t}','Team',true,now());
  INSERT INTO ims.ticket_categories (id,ticket_type,name,is_active) VALUES ('${c}','CHANGE_REQUEST','Change',true);
  INSERT INTO ims.change_environments (id,name,is_active,created_by,updated_by,created_at,updated_at) VALUES ('${e}','Prod',true,'${u}','${u}',now(),now());
  INSERT INTO ims.tickets (id,ticket_number,ticket_type,title,description,status,priority_code,category_id,owning_team_id,created_by,created_at,updated_at,version) VALUES ('${x}','CHG-000001','CHANGE_REQUEST','Test','Test','ASSESSMENT','MEDIUM','${c}','${t}','${u}',now(),now(),1);
  INSERT INTO ims.change_details (ticket_id,ticket_type,change_type,environment_id,created_at,updated_at) VALUES ('${x}','CHANGE_REQUEST','NORMAL','${e}',now(),now());`);
  await run(up); assert.equal(Number(await count()),34);
  assert.equal(await scalar('SELECT version_num FROM alembic_version'),'0007_change_scheduling');
  assert.equal(Number(await scalar('SELECT count(*) FROM ims.change_details')),1);
  assert.equal(await scalar("SELECT has_table_privilege('anon','ims.change_schedule_acknowledgements','SELECT')"),false);
  await assert.rejects(run(`UPDATE ims.change_details SET hold_previous_status='NEW' WHERE ticket_id='${x}'`),/check constraint/);
  await run(down); assert.equal(Number(await count()),33); await run(up);
  await run(`UPDATE ims.change_details SET hold_previous_status='ASSESSMENT',hold_reason='Test' WHERE ticket_id='${x}'`);
  await assert.rejects(run(down),/Change scheduling history exists/); await run('ROLLBACK');
  await run(`UPDATE ims.change_details SET hold_previous_status=NULL,hold_reason=NULL WHERE ticket_id='${x}'`);
  await run(`INSERT INTO ims.change_schedule_revisions (id,ticket_id,revision_number,planned_start_at,planned_end_at,schedule_status,created_by,created_at,confirmed_by,confirmed_at) VALUES ('${r}','${x}',1,now(),now()+interval '1 hour','CONFIRMED','${u}',now(),'${u}',now())`);
  await run(`INSERT INTO ims.change_schedule_acknowledgements (id,ticket_id,actor_id,action_name,ticket_version,conflicts,created_at) VALUES ('${a}','${x}','${u}','CONFIRM_SCHEDULE',1,'[]',now())`);
  await assert.rejects(run(down),/Change scheduling history exists/); await run('ROLLBACK');
  assert.equal(Number(await count()),34);
  console.log('PASS PostgreSQL migration, preservation, privileges, hold constraint and downgrade guard');
} finally { await pg.close(); }
