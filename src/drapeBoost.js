// CesiumJS 把影像披覆到 3D Tiles 時，預設每個瓦片只取約 1 張影像瓦片（ModelPrimitiveImagery
// 的 _computeImageryLevel），對 Terrain20M 這種 32×32 網格的地形瓦片來說太模糊。
// 這裡對標記了 drapeLevelBoost 的影像圖層，把影像層級往上加，換取更清晰的地表影像。
// 注意：_computeImageryLevel 為 Cesium 內部方法，升級 Cesium 版本時需再確認。
import { ImageryCoverage, ModelPrimitiveImagery } from 'cesium';

export function installDrapeBoost() {
  const proto = ModelPrimitiveImagery.prototype;
  const original = proto._computeImageryLevel;
  if (typeof original !== 'function' || proto.__drapeBoostInstalled) return;
  proto.__drapeBoostInstalled = true;
  proto._computeImageryLevel = function (imageryLayer, rectangle) {
    const level = original.call(this, imageryLayer, rectangle);
    const boost = imageryLayer.drapeLevelBoost ?? 0;
    return boost ? ImageryCoverage._clampImageryLevel(imageryLayer.imageryProvider, level + boost) : level;
  };
}
