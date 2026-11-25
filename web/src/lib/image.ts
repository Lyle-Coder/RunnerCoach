/** 手机照片 → 1280px 的 JPEG base64。
 *
 * 判读（体态）和检查点表截图识别都要发图给模型，所以这份压缩只能有一处：
 * 两份实现迟早一边 1280 一边 2000，token 与超时表现就对不上了。
 *
 * 为什么必须在客户端压：
 * - 体积：4 MB 的照片 base64 之后 5.4 MB，模型侧还要再解一遍，慢且容易超时；
 * - 精度：这两件事都只关心「表格/骨骼的位置」，1280px 完全够。
 *
 * 解不开的图（罕见格式）抛错，让页面说「换一张 JPG/PNG」——
 * 比悄悄发原图、然后等 60 秒超时好。
 */
export async function compress(file: File, max = 1280): Promise<{
  image: string;
  mime: string;
}> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("这张照片打不开，换一张 JPG / PNG"));
      el.src = url;
    });
    const scale = Math.min(1, max / Math.max(img.width, img.height));
    const w = Math.max(1, Math.round(img.width * scale));
    const h = Math.max(1, Math.round(img.height * scale));
    const cv = document.createElement("canvas");
    cv.width = w;
    cv.height = h;
    const ctx = cv.getContext("2d");
    if (!ctx) throw new Error("这台设备不支持图片处理");
    // 白底：PNG 透明区域转 JPEG 会变黑，判读时黑色块会被当成遮挡
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    const dataUrl = cv.toDataURL("image/jpeg", 0.82);
    const image = dataUrl.split(",")[1] || "";
    if (!image) throw new Error("照片压缩失败，换一张再试");
    return { image, mime: "image/jpeg" };
  } finally {
    URL.revokeObjectURL(url);
  }
}
