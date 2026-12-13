DROP TRIGGER IF EXISTS trg_occupancy_snapshot_guard ON occupancy_observations;
DROP FUNCTION IF EXISTS guard_snapshot_references();
DROP TABLE IF EXISTS snapshot_cleanup_queue;
