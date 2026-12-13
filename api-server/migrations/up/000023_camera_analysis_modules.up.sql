CREATE TABLE analysis_modules (
 code varchar(64) PRIMARY KEY, name varchar(200) NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO analysis_modules(code,name) VALUES ('parking','Анализ парковок');
CREATE TABLE camera_analysis_modules (
 id varchar(36) PRIMARY KEY,
 registry_camera_id integer,
 origin_registry_id integer NOT NULL,
 module_code varchar(64) NOT NULL REFERENCES analysis_modules(code),
 parking_camera_id integer UNIQUE REFERENCES cameras(camera_id) ON DELETE SET NULL,
 enabled boolean NOT NULL DEFAULT true,
 state varchar(32) NOT NULL DEFAULT 'ACTIVE',
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(origin_registry_id,module_code)
);
CREATE INDEX camera_analysis_registry_idx ON camera_analysis_modules(registry_camera_id);
