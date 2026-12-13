// Run: node tests/parking-regressions.mjs (after npm ci).
import assert from 'node:assert/strict';
import { createServer } from 'vite';
const values = new Map();
globalThis.localStorage = {
  getItem: key => values.get(key) ?? null,
  setItem: (key, value) => values.set(key, value),
  removeItem: key => values.delete(key)
};
const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' });
let count = 0;
function check(name, fn) { fn(); console.log(`PASS ${name}`); count++; }
try {
  const { buildParkings, zoneFreeCount, formatParkingLocation } = await server.ssrLoadModule('/src/api/parkings.ts');
  const { parkingMarkerOptions } = await server.ssrLoadModule('/src/components/PointsMap.tsx');
  const { useFavoriteParkings } = await server.ssrLoadModule('/src/parkings/favorites.ts');
  const { zonesApi } = await server.ssrLoadModule('/src/api/zones.ts');
  const now = Date.parse('2026-10-11T12:00:00Z');
  const camera = { camera_id: 7, title: 'Camera', address: 'Москва, улица Тестовая, 10', latitude: 55, longitude: 37, is_active: true };
  const zone = { id: 101, title: 'Зона A', camera_id: 7, capacity: 10, occupied: 6, pay: 0, location_type: 'yard', is_active: true, occupancy_updated_at: '2026-10-11T11:59:00Z', camera_info: camera };
  const zones = [zone, { ...zone, id: 102, title: 'Зона B', capacity: 20, occupied: 5, pay: 100 }];
  const parkings = buildParkings([camera], zones, now);
  check('one camera / two zones / two parkings: 10+20 and 4+15', () => {
    assert.deepEqual(parkings.map(p => [p.id,p.total_spaces,p.free_spaces,p.camera_id]), [[101,10,4,7],[102,20,15,7]]);
    assert.equal(parkings[1].price.max, 100); assert.equal(parkings[0].type, 'yard');
    assert.equal(parkings[1].title, 'Зона B');
  });
  check('camera without zones creates no phantom parking', () => assert.equal(buildParkings([camera], [], now).length, 0));
  check('camera-restricted user keeps address, coordinates and status', () => {
    const p = buildParkings(null, zones, now)[0];
    assert.equal(p.address, camera.address); assert.equal(p.latitude,55); assert.equal(p.is_operational,true);
    assert.equal(p.camera,undefined);
  });
  check('unavailable camera, inactive zone, stale and unknown observations', () => {
    assert.equal(buildParkings([{...camera,is_active:false}],zones,now)[0].is_operational,false);
    for (const patch of [{is_active:false},{occupancy_updated_at:undefined},{occupancy_updated_at:'2026-10-11T11:54:59Z'}]) {
      const p = buildParkings([camera],[{...zone,...patch}],now)[0];
      assert.equal(p.is_operational,false); assert.equal(p.free_spaces,undefined); assert.equal(p.total_spaces,10);
    }
    assert.equal(buildParkings(null,[{...zone,camera_info:null}],now)[0].is_operational,false);
  });
  check('naive timestamps are UTC; future data is not trusted', () => {
    assert.equal(buildParkings([camera],[{...zone,occupancy_updated_at:'2026-10-11T11:59:00'}],now)[0].is_operational,true);
    assert.equal(buildParkings([camera],[{...zone,occupancy_updated_at:'2026-10-11T12:05:00Z'}],now)[0].is_operational,false);
  });
  check('free count stays within capacity', () => {
    assert.equal(zoneFreeCount({...zone,free_count:999}),10);
    assert.equal(zoneFreeCount({...zone,occupied:999}),0);
    assert.equal(zoneFreeCount({...zone,occupied:undefined}),undefined);
  });
  check('missing address never displays coordinates', () => assert.equal(formatParkingLocation({...parkings[0],address:null}),'Адрес не указан'));
  check('favorites migrate by camera ID and cannot collide with zone IDs', () => {
    localStorage.setItem('parktrack.favoriteParkings.v1:u1', '[7]');
    useFavoriteParkings.getState().load('u1');
    assert.deepEqual(useFavoriteParkings.getState().ids, []);
    useFavoriteParkings.getState().migrateLegacy(parkings,'u1');
    assert.deepEqual(useFavoriteParkings.getState().ids,[101,102]);
    useFavoriteParkings.getState().toggle(101);
    useFavoriteParkings.getState().migrateLegacy(parkings,'u1');
    assert.deepEqual(useFavoriteParkings.getState().ids,[102]);
    useFavoriteParkings.getState().load('u2');
    assert.deepEqual(useFavoriteParkings.getState().ids,[]);
    useFavoriteParkings.getState().load('u1');
    assert.deepEqual(useFavoriteParkings.getState().ids,[102]);
  });
  check('favorite marker is a star; removing favorite restores normal marker', () => {
    assert.match(decodeURIComponent(parkingMarkerOptions(true,'#39755a').iconImageHref), /★/);
    assert.equal(parkingMarkerOptions(false,'#39755a').preset, 'islands#circleDotIcon');
  });
  check('overlapping markers get distinct pixel positions', () => {
    const offsets=Array.from({length:12},(_,i)=>parkingMarkerOptions(false,'#39755a',i,12).iconImageOffset.join(','));
    assert.equal(new Set(offsets).size,12);
  });
  const originalList=zonesApi.list;
  let calls=0;
  zonesApi.list=async ({offset,top}) => { calls++; return Array.from({length:Math.min(top,205-offset)},(_,i)=>({...zone,id:offset+i+1})); };
  const all=await zonesApi.listAll();
  check('parking list includes zones after first 100',()=>{ assert.equal(all.length,205);assert.equal(calls,3); });
  zonesApi.list=originalList;
  console.log(`${count} checks passed`);
} finally { await server.close(); }
