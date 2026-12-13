-- PostgreSQL enum labels cannot be dropped safely in-place.
-- Retain the additive label; disable reviewer accounts before rolling back the app.
UPDATE users SET is_active = FALSE WHERE global_role::text = 'reviewer';
