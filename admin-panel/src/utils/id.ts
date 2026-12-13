export const generateId = (): string => {
  if (globalThis.crypto?.randomUUID) {
    return globalThis.crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = Math.random() * 16 | 0;
    return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
  });
};

export const genZoneId = () => `zone_${generateId().slice(0,8)}`;
export const genLotId = (zoneId: string) => `${zoneId}_lot_${generateId().slice(0,6)}`;
