/**
 * Converts a click on the (downscaled) preview image into pixel coordinates of the full
 * processed raster, using the GDAL convention (origin = top-left corner, y down).
 * The preview covers exactly the processed raster, so scaling is linear in both axes.
 */
export function clickToPixel(
  click: { x: number; y: number },
  displayed: { width: number; height: number },
  raster: { width: number; height: number },
): { pixel_x: number; pixel_y: number } {
  const clamp = (v: number, max: number) => Math.min(Math.max(v, 0), max);
  return {
    pixel_x: Math.round(clamp((click.x / displayed.width) * raster.width, raster.width) * 10) / 10,
    pixel_y: Math.round(clamp((click.y / displayed.height) * raster.height, raster.height) * 10) / 10,
  };
}

export function pixelToDisplay(
  pixel: { pixel_x: number; pixel_y: number },
  displayed: { width: number; height: number },
  raster: { width: number; height: number },
): { left: number; top: number } {
  return {
    left: (pixel.pixel_x / raster.width) * displayed.width,
    top: (pixel.pixel_y / raster.height) * displayed.height,
  };
}
