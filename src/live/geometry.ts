import type { Geometry, Position } from 'geojson';
import { num, row, str, type Row } from './model';
const point = (v: unknown): v is [number, number] =>
  Array.isArray(v) &&
  v.length === 2 &&
  v.every((n) => typeof n === 'number' && Number.isFinite(n)) &&
  Math.abs(v[0]) <= 180 &&
  Math.abs(v[1]) <= 90;
const ring = (v: unknown): v is Position[] =>
  Array.isArray(v) &&
  v.length >= 4 &&
  v.every(point) &&
  v[0][0] === v[v.length - 1][0] &&
  v[0][1] === v[v.length - 1][1];
export function geometry(event: Row): Geometry | null {
  // No hosts, AI facilities, tactical positions, or invented geometry.
  if (['cyber', 'ai', 'conflict'].includes(str(event.domain))) return null;
  const geo = row(event.geo);
  if (!['issuer_point', 'issuer_area', 'public_place', 'approximate', 'schematic'].includes(str(geo.precision)))
    return null;
  if (geo.type === 'point' && point(geo.coords)) return { type: 'Point', coordinates: geo.coords };
  if (geo.type !== 'area') return null;
  const shape = row(geo.coords);
  if (
    shape.type === 'Polygon' &&
    Array.isArray(shape.coordinates) &&
    shape.coordinates.length &&
    shape.coordinates.every(ring)
  )
    return { type: 'Polygon', coordinates: shape.coordinates };
  if (
    shape.type === 'MultiPolygon' &&
    Array.isArray(shape.coordinates) &&
    shape.coordinates.length &&
    shape.coordinates.every((p) => Array.isArray(p) && p.length && p.every(ring))
  )
    return { type: 'MultiPolygon', coordinates: shape.coordinates as Position[][][] };
  const circle = row(geo.circle),
    radius = num(circle.radius_km);
  if (geo.precision !== 'issuer_area' || !point(circle.center) || radius === null || radius <= 0 || radius > 20000)
    return null;
  const [lon, lat] = circle.center,
    rad = Math.PI / 180,
    angular = radius / 6371.0088;
  const coordinates: Position[] = Array.from({ length: 72 }, (_, i) => {
    const bearing = (2 * Math.PI * i) / 72,
      start = lat * rad;
    const latitude = Math.asin(
      Math.sin(start) * Math.cos(angular) + Math.cos(start) * Math.sin(angular) * Math.cos(bearing),
    );
    const longitude =
      lon * rad +
      Math.atan2(
        Math.sin(bearing) * Math.sin(angular) * Math.cos(start),
        Math.cos(angular) - Math.sin(start) * Math.sin(latitude),
      );
    return [((longitude / rad + 540) % 360) - 180, latitude / rad];
  });
  coordinates.push([...coordinates[0]]);
  return { type: 'Polygon', coordinates: [coordinates] };
}
