# coding=utf-8
"""
每日热点全景聚合工具（D1 薄壳原则：单日聚合逻辑全部下沉至 mcp_server/tools/）

复用 ParserService（严格 mode=ro）与 AnalyticsTools 的相似度/关键词/权重算法，
为 Web 层 /api/daily/{date}/overview 与 MCP 消费者提供结构化的单日全景数据。
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from ..services.data_service import DataService
from ..utils.errors import DataNotFoundError, MCPError
from .analytics import AnalyticsTools, calculate_news_weight

_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_WORD_RE = re.compile(r"[a-z0-9]{2,}")


def _title_index_tokens(title: str) -> Set[str]:
    """为中文/英文标题生成快速倒排索引 token（中文 2-gram + 英文词），用于跨平台同题候选召回"""
    lowered = title.lower()
    tokens: Set[str] = set(_WORD_RE.findall(lowered))
    for seg in _CJK_RE.findall(lowered):
        for i in range(len(seg) - 1):
            tokens.add(seg[i : i + 2])
    return tokens


def _parse_hhmm_minutes(value: str) -> Optional[int]:
    """将 'HH-MM' 或 'HH:MM' 转为当日分钟数"""
    if not value:
        return None
    text = str(value).strip().replace(":", "-")
    parts = text.split("-")
    if len(parts) < 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
    except ValueError:
        return None
    return None


def _duration_minutes(first_time: str, last_time: str) -> int:
    start = _parse_hhmm_minutes(first_time)
    end = _parse_hhmm_minutes(last_time)
    if start is None or end is None or end < start:
        return 0
    return end - start


class DailyDigestTools:
    """每日热点全景聚合工具类"""

    def __init__(
        self,
        project_root: str = None,
        readonly: bool = True,
        data_root: str = None,
        output_root: str = None,
    ):
        self.data_service = DataService(
            project_root, readonly=readonly, data_root=data_root, output_root=output_root
        )
        self._analytics = AnalyticsTools(
            project_root, readonly=readonly, data_root=data_root, output_root=output_root
        )

    def resolve_target_date(self, date: Optional[str] = None) -> Optional[str]:
        """解析目标日期（支持 None / 'latest' 自动回落至最新有数据的热榜日期）"""
        if not date or date == "latest":
            dates = self.data_service.parser.get_available_dates("news")
            return dates[0] if dates else None
        return date

    def get_daily_overview(
        self,
        date: Optional[str] = None,
        top_events: int = 20,
        top_timeline: int = 8,
        similarity_threshold: float = 0.58,
    ) -> Dict:
        """
        汇总单日热点全景数据（严格只读，兼容缺 RSS/缺 AI 筛选表的旧日库）。
        """
        try:
            resolved_date = self.resolve_target_date(date)
            if not resolved_date:
                return {
                    "success": False,
                    "error": {
                        "code": "DATA_NOT_FOUND",
                        "message": "暂无可用的历史数据日期",
                    },
                }

            try:
                target_dt = datetime.strptime(resolved_date, "%Y-%m-%d")
            except ValueError:
                return {
                    "success": False,
                    "error": {
                        "code": "INVALID_PARAMETER",
                        "message": f"日期格式无效: {resolved_date}（须为 YYYY-MM-DD）",
                    },
                }

            parser = self.data_service.parser
            try:
                all_titles, id_to_name, _ = parser.read_all_titles_for_date(
                    date=target_dt, db_type="news"
                )
            except DataNotFoundError:
                return {
                    "success": False,
                    "error": {
                        "code": "DATA_NOT_FOUND",
                        "message": f"未找到 {resolved_date} 的热榜数据",
                    },
                }

            ai_filter_data = parser.get_ai_filter_data(target_dt)
            title_changes = parser.get_title_changes_for_date(target_dt, limit=50)
            source_health = parser.get_daily_source_health_summary(target_dt)
            rss_dist = parser.get_rss_distribution_for_date(target_dt)
            heatmap = parser.get_hourly_platform_activity(target_dt)

            title_change_counts = Counter(tc["news_item_id"] for tc in title_changes)
            item_tags_map = ai_filter_data.get("item_tags") or {}

            # 1. 展平当日热榜条目并计算权重
            flat_news: List[Dict] = []
            platform_counts: Counter = Counter()
            for platform_id, titles in all_titles.items():
                platform_name = id_to_name.get(platform_id, platform_id)
                platform_counts[platform_id] += len(titles)
                for title, info in titles.items():
                    ranks = info.get("ranks") or []
                    best_rank = min(ranks) if ranks else 999
                    first_rank = ranks[0] if ranks else best_rank
                    item = {
                        "id": info.get("id"),
                        "title": title,
                        "platform": platform_id,
                        "platform_name": platform_name,
                        "ranks": ranks,
                        "rank": best_rank,
                        "first_rank": first_rank,
                        "count": int(info.get("count") or len(ranks) or 1),
                        "url": info.get("url") or info.get("mobileUrl") or "",
                        "first_time": info.get("first_time") or "",
                        "last_time": info.get("last_time") or "",
                    }
                    item["weight"] = calculate_news_weight(item)
                    flat_news.append(item)

            # 2. 跨平台同题事件聚合（倒排索引加速）
            aggregated_groups = self._cluster_events(flat_news, similarity_threshold)
            multi_platform_total = sum(1 for g in aggregated_groups if len(g["platform_map"]) > 1)
            top_groups = aggregated_groups[: max(1, min(top_events, 50))]

            # 批量读取代表条目排名轨迹（用于事件 sparkline 与 Top 8 全天曲线）
            rep_ids = [g["rep"]["id"] for g in top_groups if g["rep"].get("id") is not None]
            batch_ranks = parser.get_rank_histories_batch(target_dt, rep_ids)
            crawl_times = batch_ranks.get("crawl_times") or []
            rank_series_map = batch_ranks.get("series") or {}

            events: List[Dict] = []
            for group in top_groups:
                rep = group["rep"]
                rep_id = rep.get("id")
                member_ids = [m["id"] for m in group["members"] if m.get("id") is not None]

                # 汇总组内 AI 标签（同一标签保留最高相关度）
                merged_tags: Dict[str, Dict] = {}
                for mid in member_ids:
                    for tag_info in item_tags_map.get(mid, []):
                        tname = tag_info["tag"]
                        prev = merged_tags.get(tname)
                        if prev is None or tag_info["relevance_score"] > prev["relevance_score"]:
                            merged_tags[tname] = dict(tag_info)
                ai_tags = sorted(
                    merged_tags.values(),
                    key=lambda x: (-x["relevance_score"], x["priority"]),
                )

                platforms_out = sorted(
                    group["platform_map"].values(),
                    key=lambda p: (p["best_rank"], p["id"]),
                )

                first_seen = min((m["first_time"] for m in group["members"] if m["first_time"]), default="")
                last_seen = max((m["last_time"] for m in group["members"] if m["last_time"]), default="")
                tc_count = sum(title_change_counts.get(mid, 0) for mid in member_ids)

                full_track = rank_series_map.get(rep_id, [])
                sparkline = self._downsample_sparkline(full_track, max_points=24)

                events.append(
                    {
                        "event_id": rep_id,
                        "title": rep["title"],
                        "url": rep["url"],
                        "representative_platform": rep["platform"],
                        "representative_platform_name": rep["platform_name"],
                        "platforms": platforms_out,
                        "platform_count": len(platforms_out),
                        "is_multi_platform": len(platforms_out) > 1,
                        "best_rank": group["best_rank"],
                        "avg_rank": round(group["avg_rank"], 1),
                        "appearance_count": group["appearance_count"],
                        "aggregate_weight": round(group["aggregate_weight"], 2),
                        "first_seen": first_seen,
                        "last_seen": last_seen,
                        "duration_minutes": _duration_minutes(first_seen, last_seen),
                        "ai_tags": ai_tags[:5],
                        "max_relevance": ai_tags[0]["relevance_score"] if ai_tags else 0.0,
                        "title_change_count": tc_count,
                        "sparkline": sparkline,
                    }
                )

            # 3. 24h Top 8 冲榜轨迹
            top_tracks = []
            for ev in events[: max(1, min(top_timeline, 12))]:
                eid = ev["event_id"]
                if eid is None:
                    continue
                top_tracks.append(
                    {
                        "news_id": eid,
                        "title": ev["title"],
                        "platform_id": ev["representative_platform"],
                        "platform_name": ev["representative_platform_name"],
                        "best_rank": ev["best_rank"],
                        "ranks": rank_series_map.get(eid, []),
                    }
                )

            # 4. 来源分布 + 当日关键词共现
            hotlist_total = len(flat_news)
            rss_total = rss_dist["total_items"]
            combined_total = hotlist_total + rss_total
            hotlist_platforms = [
                {
                    "id": pid,
                    "name": id_to_name.get(pid, pid),
                    "count": cnt,
                }
                for pid, cnt in sorted(platform_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
            keyword_cooccurrence = self._compute_cooccurrence(all_titles, min_frequency=2, top_n=15)

            # 5. 新晋飙升榜（排名跃升或晚间新晋 Top 10）
            rising_fast = self._compute_rising_fast(flat_news, crawl_times, limit=10)

            summary = {
                "date": resolved_date,
                "platform_count": len(all_titles),
                "rss_feed_count": rss_dist["active_feeds"],
                "raw_hotlist_count": hotlist_total,
                "rss_item_count": rss_total,
                "event_count": len(aggregated_groups),
                "multi_platform_event_count": multi_platform_total,
                "ai_filtered_count": ai_filter_data["total_hits"],
                "crawl_rounds": source_health["hotlist"]["crawl_rounds"],
                "rss_crawl_rounds": source_health["rss"]["crawl_rounds"],
                "title_change_count": len(title_changes),
                "time_span": source_health["time_span"],
            }

            return {
                "success": True,
                "date": resolved_date,
                "summary": summary,
                "source_health": source_health,
                "events": events,
                "timeline": {
                    "crawl_times": crawl_times,
                    "top_tracks": top_tracks,
                    "heatmap": heatmap,
                },
                "ai_filter": {
                    "available": ai_filter_data["available"],
                    "total_hits": ai_filter_data["total_hits"],
                    "tags": ai_filter_data["tags"],
                },
                "source_distribution": {
                    "hotlist_total": hotlist_total,
                    "rss_total": rss_total,
                    "hotlist_ratio": round(hotlist_total / combined_total, 4) if combined_total else 0.0,
                    "rss_ratio": round(rss_total / combined_total, 4) if combined_total else 0.0,
                    "hotlist_platforms": hotlist_platforms,
                    "rss_feeds": rss_dist["feeds"],
                    "keyword_cooccurrence": keyword_cooccurrence,
                },
                "anomalies": {
                    "title_changes": title_changes,
                    "rising_fast": rising_fast,
                },
            }
        except MCPError as e:
            return {"success": False, "error": e.to_dict()}
        except Exception as e:
            return {"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(e)}}

    def _cluster_events(self, flat_news: List[Dict], threshold: float) -> List[Dict]:
        """基于中文 2-gram / 英文词倒排索引 + 标题相似度的快速跨平台同题事件聚合"""
        ordered = sorted(flat_news, key=lambda x: (-x["weight"], x["rank"], x["title"]))
        groups: List[Dict] = []
        token_index: Dict[str, List[int]] = defaultdict(list)

        for item in ordered:
            tokens = _title_index_tokens(item["title"])
            hit_counts: Counter = Counter()
            for tok in tokens:
                for gidx in token_index.get(tok, ()):
                    hit_counts[gidx] += 1

            # 至少命中 2 个 2-gram/词（或标题很短时命中 1 个）才做精确相似度比对
            min_hits = 2 if len(tokens) >= 4 else 1
            best_idx = -1
            best_sim = 0.0
            for gidx, hits in hit_counts.items():
                if hits < min_hits:
                    continue
                grp = groups[gidx]
                sim = self._analytics._calculate_similarity(item["title"], grp["rep"]["title"])
                if sim >= threshold and sim > best_sim:
                    best_sim = sim
                    best_idx = gidx

            if best_idx >= 0:
                grp = groups[best_idx]
                grp["members"].append(item)
                pid = item["platform"]
                existing_p = grp["platform_map"].get(pid)
                if existing_p is None or item["rank"] < existing_p["best_rank"]:
                    grp["platform_map"][pid] = {
                        "id": pid,
                        "name": item["platform_name"],
                        "best_rank": item["rank"],
                        "news_id": item["id"],
                        "url": item["url"],
                    }
            else:
                gidx = len(groups)
                pid = item["platform"]
                groups.append(
                    {
                        "rep": item,
                        "members": [item],
                        "platform_map": {
                            pid: {
                                "id": pid,
                                "name": item["platform_name"],
                                "best_rank": item["rank"],
                                "news_id": item["id"],
                                "url": item["url"],
                            }
                        },
                    }
                )
                for tok in tokens:
                    token_index[tok].append(gidx)

        for grp in groups:
            ranks = [m["rank"] for m in grp["members"] if m["rank"] < 999]
            grp["best_rank"] = min(ranks) if ranks else 999
            grp["avg_rank"] = sum(ranks) / len(ranks) if ranks else 999.0
            grp["appearance_count"] = sum(m["count"] for m in grp["members"])
            total_w = sum(m["weight"] for m in grp["members"])
            platform_boost = 1.0 + 0.35 * max(0, len(grp["platform_map"]) - 1)
            grp["aggregate_weight"] = total_w * platform_boost

        groups.sort(
            key=lambda g: (
                -g["aggregate_weight"],
                -len(g["platform_map"]),
                g["best_rank"],
            )
        )
        return groups

    def _compute_cooccurrence(
        self, all_titles: Dict, min_frequency: int = 2, top_n: int = 15
    ) -> List[Dict]:
        """复用 AnalyticsTools 关键词提取计算指定日期的关键词共现对"""
        cooccurrence: Counter = Counter()
        pair_samples: Dict[Tuple[str, str], List[str]] = defaultdict(list)

        for titles in all_titles.values():
            for title in titles.keys():
                kws = sorted(set(self._analytics._extract_keywords(title)))
                if len(kws) < 2:
                    continue
                for i in range(len(kws)):
                    for j in range(i + 1, len(kws)):
                        pair = (kws[i], kws[j])
                        cooccurrence[pair] += 1
                        if len(pair_samples[pair]) < 3 and title not in pair_samples[pair]:
                            pair_samples[pair].append(title)

        filtered = [(pair, cnt) for pair, cnt in cooccurrence.items() if cnt >= min_frequency]
        filtered.sort(key=lambda x: (-x[1], x[0]))
        return [
            {
                "keyword1": k1,
                "keyword2": k2,
                "count": cnt,
                "sample_titles": pair_samples[(k1, k2)],
            }
            for (k1, k2), cnt in filtered[:top_n]
        ]

    @staticmethod
    def _compute_rising_fast(
        flat_news: List[Dict], crawl_times: List[str], limit: int = 10
    ) -> List[Dict]:
        """筛选当日排名跃升最快或中途新晋冲入前十的异动条目"""
        first_crawl = crawl_times[0] if crawl_times else ""
        candidates = []
        for item in flat_news:
            ranks = item.get("ranks") or []
            if not ranks:
                continue
            first_rank = int(ranks[0])
            best_rank = int(min(ranks))
            jump = max(0, first_rank - best_rank)
            is_new_top = bool(first_crawl and item["first_time"] and item["first_time"] > first_crawl and best_rank <= 10)
            if jump >= 3 or is_new_top:
                score = jump * 2.0 + (15.0 - min(best_rank, 15)) + (8.0 if is_new_top else 0.0)
                candidates.append(
                    {
                        "news_id": item["id"],
                        "title": item["title"],
                        "platform_id": item["platform"],
                        "platform_name": item["platform_name"],
                        "first_rank": first_rank,
                        "best_rank": best_rank,
                        "rank_jump": jump,
                        "is_new_entry": is_new_top,
                        "first_seen": item["first_time"],
                        "url": item["url"],
                        "_score": score,
                    }
                )
        candidates.sort(key=lambda x: (-x["_score"], -x["rank_jump"], x["best_rank"]))
        for c in candidates:
            c.pop("_score", None)
        return candidates[:limit]

    @staticmethod
    def _downsample_sparkline(track: List[Optional[int]], max_points: int = 24) -> List[Optional[int]]:
        """将全天排名轨迹压缩为最多 max_points 点（保留 None 断点与最优值）"""
        if len(track) <= max_points:
            return list(track)
        bucket_size = len(track) / max_points
        out: List[Optional[int]] = []
        for i in range(max_points):
            start = int(i * bucket_size)
            end = max(start + 1, int((i + 1) * bucket_size))
            vals = [v for v in track[start:end] if v is not None]
            out.append(min(vals) if vals else None)
        return out
