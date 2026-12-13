DELETE FROM camera_analysis_modules WHERE module_code='video_analytics';
DELETE FROM analysis_modules WHERE code='video_analytics';
DROP TABLE video_preview_frames, video_analysis_runs, video_observations;
