WITH pilot(name,city,provider,stream_url) AS (VALUES
 ('Волгоградский проспект · метро Кузьминки', 'Москва', 'Инетком',
  'https://cameras.inetcom.ru/hls/camera12_4.m3u8'),
 ('iCity · Третье транспортное кольцо', 'Москва', 'Videocam Online',
  'https://rtsp2.videocam.online/live/iCity.stream/playlist.m3u8'),
 ('Советская площадь · вид 2', 'Данилов', 'АТЭЛ',
  'https://cam.atel76.ru/hls/mvs/240mv.m3u8')
)
INSERT INTO camera_registry.cameras(name,city,provider,source_type,stream_url,notes)
SELECT name,city,provider,'Дорожная инфраструктура',stream_url,'video-analytics-pilot'
FROM pilot
WHERE NOT EXISTS (SELECT 1 FROM camera_registry.cameras c WHERE c.stream_url=pilot.stream_url)
ON CONFLICT DO NOTHING;
