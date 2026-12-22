// Run in a scratch Node project containing @electric-sql/pglite.
// Arguments: offline base through 0003, 0003:0004, 0004:0005, 0005:0004 SQL files.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const [base, foundation, upgrade, downgrade] = process.argv.slice(2).map(f=>readFileSync(f,'utf8'));
const pg=new PGlite();
const run=s=>pg.exec(s);
const scalar=async s=>Object.values((await pg.query(s)).rows[0])[0];
const count=()=>scalar("SELECT count(*) FROM information_schema.tables WHERE table_schema='ims' AND table_type='BASE TABLE'");
const id=n=>'00000000-0000-0000-0000-'+String(n).padStart(12,'0');
const [u,t,c,e,x,y,r,r2,a]=[1,2,3,4,5,6,7,8,9].map(id);
try {
  await run("CREATE ROLE anon; CREATE ROLE authenticated;");
  await run(base); await run(foundation);
  assert.equal(Number(await count()),29);
  await run(upgrade); assert.equal(Number(await count()),31);
  assert.equal(await scalar('SELECT version_num FROM alembic_version'),'0005_change_assessment');
  assert.equal(await scalar("SELECT has_table_privilege('anon','ims.change_schedule_revisions','SELECT')"),false);
  assert.equal(await scalar("SELECT has_table_privilege('authenticated','ims.change_action_requests','INSERT')"),false);
  await run(downgrade); assert.equal(Number(await count()),29);
  await run(upgrade); assert.equal(Number(await count()),31);
  console.log('PASS PostgreSQL upgrade, empty downgrade, re-upgrade, privileges');
  await run(`INSERT INTO ims.app_users (id,username,email,display_name,role,is_active,activation_status,created_at,updated_at) VALUES ('${u}','test','test@example.test','Test','ADMIN',true,'ACTIVE',now(),now());
  INSERT INTO ims.teams (id,name,is_active,created_at) VALUES ('${t}','Team',true,now());
  INSERT INTO ims.ticket_categories (id,ticket_type,name,is_active) VALUES ('${c}','CHANGE_REQUEST','Change',true);
  INSERT INTO ims.change_environments (id,name,is_active,created_by,updated_by,created_at,updated_at) VALUES ('${e}','Prod',true,'${u}','${u}',now(),now());
  ${[x,y].map((v,i)=>`INSERT INTO ims.tickets (id,ticket_number,ticket_type,title,description,status,priority_code,category_id,owning_team_id,created_by,created_at,updated_at,version) VALUES ('${v}','CHG-00000${i+1}','CHANGE_REQUEST','Test','Test','ASSESSMENT','MEDIUM','${c}','${t}','${u}',now(),now(),1);
  INSERT INTO ims.change_details (ticket_id,ticket_type,change_type,environment_id,created_at,updated_at) VALUES ('${v}','CHANGE_REQUEST','NORMAL','${e}',now(),now());`).join('\n')}`);
  const revision=(rid,ticket,n,start='2027-01-15 09:00+00',end='2027-01-15 10:00+00')=>`INSERT INTO ims.change_schedule_revisions (id,ticket_id,revision_number,planned_start_at,planned_end_at,schedule_status,created_by,created_at) VALUES ('${rid}','${ticket}',${n},'${start}','${end}','PROPOSED','${u}',now())`;
  await run(revision(r,x,1));
  await assert.rejects(run(revision(r2,x,2)),/unique/);
  await assert.rejects(run(revision(r2,y,1,'2027-01-15 11:00+00')),/check constraint/);
  await assert.rejects(run(`UPDATE ims.change_details SET current_schedule_revision_id='${r}' WHERE ticket_id='${y}'`),/foreign key/);
  await run(`UPDATE ims.change_details SET current_schedule_revision_id='${r}' WHERE ticket_id='${x}'`);
  await run(`UPDATE ims.change_schedule_revisions SET schedule_status='SUPERSEDED' WHERE id='${r}'`);
  await run(revision(r2,x,2));
  const action=key=>`INSERT INTO ims.change_action_requests (id,actor_id,ticket_id,action_name,idempotency_key,request_hash,created_at,expires_at) VALUES ('${key}','${u}','${x}','CREATE','example','hash',now(),now()+interval '7 days')`;
  await run(action(a)); await assert.rejects(run(action(id(10))),/unique/);
  await assert.rejects(run(downgrade),/Change assessment data exists/); await run('ROLLBACK');
  assert.equal(Number(await count()),31);
  console.log('PASS PostgreSQL schedule constraints, ticket ownership, idempotency uniqueness and populated downgrade guard');
} finally {await pg.close();}
