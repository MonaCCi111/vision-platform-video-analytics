DELETE FROM camera_registry.cameras WHERE notes='video-analytics-pilot'
AND stream_url IN ('https://cameras.inetcom.ru/hls/camera12_4.m3u8',
                  'https://rtsp2.videocam.online/live/iCity.stream/playlist.m3u8',
                  'https://cam.atel76.ru/hls/mvs/240mv.m3u8');
