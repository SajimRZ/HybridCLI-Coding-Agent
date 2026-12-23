import tempfile, unittest
from pathlib import Path
from core.database import Database
from core.task_manager import TaskManager
from core.workflow_loader import WorkflowLoader
from core.execution_engine import ExecutionEngine, SimulatedWorker, ExecutionError

class ExecutionEngineTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
  wf=self.root/"workflows"/"demo"; wf.mkdir(parents=True)
  (wf/"workflow.json").write_text('{"name":"demo","version":"1.0","description":"Test","stages":[{"id":"one","instructions":"one.md","next":"two"},{"id":"two","instructions":"two.md","next":null}]}',encoding="utf-8")
  (wf/"one.md").write_text("Do one",encoding="utf-8"); (wf/"two.md").write_text("Do two",encoding="utf-8")
  self.db=Database(self.root/"database"/"test.db"); self.loader=WorkflowLoader(self.root/"workflows")
  self.manager=TaskManager(self.db,self.loader,self.root/"tasks"/"active")
  self.engine=ExecutionEngine(self.db,self.manager,self.loader)
 def tearDown(self): self.db.close(); self.temp.cleanup()
 def test_simulated_run_completes_stages_in_order(self):
  task=self.manager.create_task("demo","Test objective")
  result=self.engine.run(task["id"],SimulatedWorker())
  self.assertEqual(result["status"],"COMPLETED"); self.assertEqual(result["current_stage"],"")
  runs=self.engine.stage_runs(task["id"])
  self.assertEqual([r["stage_id"] for r in runs],["one","two"])
  self.assertTrue(all(r["status"]=="COMPLETED" for r in runs))
  self.assertEqual(len(result["events"]),5)
 def test_max_stages_pauses_at_next_stage(self):
  task=self.manager.create_task("demo","Test objective")
  result=self.engine.run(task["id"],SimulatedWorker(),max_stages=1)
  self.assertEqual(result["status"],"QUEUED"); self.assertEqual(result["current_stage"],"two")
 def test_terminal_task_cannot_run_again(self):
  task=self.manager.create_task("demo","Test objective")
  self.engine.run(task["id"],SimulatedWorker())
  with self.assertRaises(ExecutionError): self.engine.run(task["id"],SimulatedWorker())

if __name__=="__main__": unittest.main()
