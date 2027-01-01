"use strict";

const videoMetrics = (() => {
  const counts = {
    view: "播放量", danmaku: "弹幕量", reply: "评论量",
    favorite: "收藏量", coin: "投币量", like: "点赞量",
  };
  const divisors = ["danmaku", "reply", "favorite", "like"];
  const ratios = Object.fromEntries(
    divisors.map((key) => ["per_" + key, "播放 ÷ " + counts[key].slice(0, -1)]),
  );
  const integer = new Intl.NumberFormat("zh-CN");
  const decimal = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const valid = (n) => Number.isSafeInteger(n) && n >= 0;

  function measure(raw, fallback = {}) {
    const result = {};
    for (const key of Object.keys(counts)) {
      const value = valid(raw?.[key]) ? raw[key] : fallback[key];
      result[key] = valid(value) ? value : null;
    }
    for (const key of divisors) {
      result["per_" + key] = result.view !== null && result[key] > 0 ? result.view / result[key] : null;
    }
    return result;
  }

  function cached(v) {
    return measure({
      view: v.play_count, danmaku: v.danmaku_count, reply: v.reply_count,
      favorite: v.favorite_count, coin: v.coin_count, like: v.like_count,
    });
  }

  function latest(v) {
    try {
      return JSON.parse(v.latest_json || "{}") || {};
    } catch {
      return {};
    }
  }

  function format(key, value) {
    if (value == null) return "—";
    if (!ratios[key]) return integer.format(value);
    return value > 0 && value < 0.005 ? "＜0.01" : decimal.format(value);
  }

  function sort(rows, key, descending) {
    // The API supplies newest-first rows. Stable ties retain this order.
    if (key === "time") return descending ? rows : rows.reverse();
    const direction = descending ? -1 : 1;
    if (key === "author")
      return rows.sort((a, b) => direction * a.uploader_name.localeCompare(b.uploader_name, "zh-CN"));
    const value = key === "size" ? (v) => v.file_bytes : (v) => v.metrics[key];
    return rows.sort((a, b) => {
      const x = value(a), y = value(b);
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return direction * (x - y);
    });
  }

  return { counts, ratios, measure, cached, latest, format, sort };
})();

if (typeof module !== "undefined") module.exports = videoMetrics;
