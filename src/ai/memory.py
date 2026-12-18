"""
장기기억 관리 시스템
"""
from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING
from datetime import date, datetime
import re

from .date_query_parser import DateQueryMatch, DateQueryParser
from .knowledge_map import _tokens as _knowledge_tokens
from .memory_types import CURRENT_MEMORY_SCHEMA_VERSION, MemoryChunk, MemoryEntry, create_memory_entry
from ..core.app_paths import load_json_data, resolve_user_storage_path, save_json_data

if TYPE_CHECKING:
    from .embedding import EmbeddingGenerator


_MIGRATED_MEMORY_REQUIRED_FIELDS = (
    "source",
    "memory_type",
    "importance_reason",
    "retrieval_count",
    "last_used_at",
    "confidence",
    "user_confirmed",
    "entity_names",
    "conversation_id",
    "expires_at",
    "schema_version",
    "migration_meta",
    "aliases",
    "trigger_terms",
    "linked_memory_ids",
    "activation_weight",
    "last_activated_at",
    "embedding_provider",
    "embedding_model",
)

_RAW_KO_PARTICLE = re.compile(r"(?<=.{2})(?:(?:에서|으로|에게|부터|까지|에|로)[는도만]?|[은는이가을를의와과도만])$")
_RAW_STOP_WORDS = frozenset("""
    전에 그때 기억 알려줘 뭐였지 말했던 했어 하는 오늘 어제 내일 지금 생각 작업 내용 대화 어디 언제 누구 어떤 무슨
    the an and or of to in on at for with is are was were do does did it this that
    what which when where who how remember about you we they me my your can could would
    から まで には では とは にも でも
""".split())
_RAW_JA_FUNCTION_WORD = re.compile(
    r"(?:(?:これ|それ|あれ|どれ|どこ|いつ)(?:です|でした|だった)?|で?す|(?:で|ま)?した|ます|する|ある|いる)(?:か|ね|よ)?"
)

_QUERY_TYPE_PATTERNS = {
    "promise": ("기억해줘", "리마인드", "알려줘", "까먹지", "약속"),
    "preference": ("좋아", "싫어", "선호", "취향", "편해", "익숙"),
    "event": ("일정", "예약", "회의", "내일", "오늘", "시간", "날짜"),
    "task": ("해야", "할 일", "정리", "작업", "TODO", "todo"),
    "relationship": ("호칭", "관계", "애칭", "성격"),
}


def _raw_english_phrases(text: str, matched: set[str]):
    """문장부호와 줄바꿈을 넘지 않고 서로 다른 실질 단어 두 개를 담은 짧은 구절을 찾는다."""
    for run in re.split(r"[^a-z0-9 \t]+", text.lower()):
        words = run.split()
        for size in (2, 3):
            for offset in range(len(words) - size + 1):
                phrase = tuple(words[offset : offset + size])
                if len(matched.intersection(phrase)) >= 2:
                    yield phrase


@dataclass
class MemoryActivationResult:
    """활성화 검색 결과와 점수 근거."""

    memory: MemoryEntry
    activation_score: float
    similarity_score: float
    keyword_score: float
    recent_context_score: float
    link_score: float = 0.0
    direct_match_score: float = 0.0


class MemorySearchChanged(RuntimeError):
    """임베딩 대기 중 생성기 또는 검색 대상 원본이 변경됐다."""


class RequestEmbeddingCache:
    """요청 하나에서 같은 제공자·모델·용도의 입력만 재사용한다."""

    def __init__(self):
        self.values = {}
        self.hits = 0
        self.misses = 0
        self.prefetch_query = ""
        self._prepared = {}
        self._failed = set()

    @staticmethod
    def _key(generator, text, purpose="query"):
        return (getattr(generator, "provider", ""), getattr(generator, "model", ""), purpose, text)

    def pending_queries(self, generator, recent):
        texts = dict.fromkeys((recent, self.prefetch_query))
        known = self.values.keys() | self._prepared.keys() | self._failed
        return [text for text in texts if text and self._key(generator, text) not in known]

    def prepare(self, generator, text, vector):
        # 사용 시점에만 misses를 집계하고, 실패한 질의도 같은 요청에서 다시 보내지 않는다.
        self._prepared[self._key(generator, text)] = vector

    async def embed(self, generator, text, purpose="query"):
        key = self._key(generator, text, purpose)
        if key in self.values:
            self.hits += 1
            return self.values[key]
        if key in self._failed:
            raise RuntimeError("병렬 질의 임베딩 실패")
        self.misses += 1
        if key in self._prepared:
            value = self._prepared.pop(key)
            if value is None:
                self._failed.add(key)
                raise RuntimeError("병렬 질의 임베딩 실패")
        else:
            value = await generator.embed(text)
        self.values[key] = value
        return value


class MemoryManager:
    """장기기억 관리자"""
    
    def __init__(
        self,
        memory_file: str | Path | None = None,
        embedding_generator: Optional[EmbeddingGenerator] = None
    ):
        """
        Args:
            memory_file: 기억 저장 JSON 파일 경로
            embedding_generator: 임베딩 생성기 (옵션)
        """
        target_file = memory_file if memory_file is not None else "memory.json"
        self.memory_file = resolve_user_storage_path(target_file)
        self.embedding_generator = embedding_generator
        self.date_query_parser = DateQueryParser()
        self.memories: List[MemoryEntry] = []
        self._raw_chunk_embedding_cache: Dict[tuple, List[float]] = {}
        
        # 파일에서 기억 로드
        self.load()
        
        print(f"[Memory] 기억 파일: {self.memory_file}")
        print(f"[Memory] 로드된 기억 수: {len(self.memories)}")
    
    def _current_embedding_source(self) -> tuple[str | None, str | None]:
        """현재 연결된 임베딩 생성기의 제공자와 모델을 반환한다."""
        if not self.embedding_generator:
            return None, None
        provider = str(getattr(self.embedding_generator, "provider", "voyage") or "voyage").strip().lower()
        model = str(getattr(self.embedding_generator, "model", "") or "").strip()
        return provider or None, model or None

    def _embedding_matches_current_source(self, memory: MemoryEntry) -> bool:
        """저장된 임베딩이 현재 생성기와 같은 출처인지 확인한다."""
        if not getattr(memory, "embedding", None):
            return False
        current_provider, current_model = self._current_embedding_source()
        if not current_provider or not current_model:
            return True
        memory_provider = str(getattr(memory, "embedding_provider", "") or "").strip().lower()
        memory_model = str(getattr(memory, "embedding_model", "") or "").strip()
        return memory_provider == current_provider and memory_model == current_model

    def _embedding_is_stale(self, memory: MemoryEntry) -> bool:
        """임베딩은 있지만 현재 생성기와 출처가 다르면 재생성 대상으로 본다."""
        if not getattr(memory, "embedding", None):
            return False
        return not self._embedding_matches_current_source(memory)

    def mark_unknown_embeddings_source(self, provider: str, model: str) -> int:
        """출처가 비어 있는 기존 임베딩을 지정한 제공자/모델로 표시한다."""
        normalized_provider = str(provider or "").strip().lower()
        normalized_model = str(model or "").strip()
        if not normalized_provider or not normalized_model:
            return 0

        updated = 0
        for memory in self.memories:
            if not getattr(memory, "embedding", None):
                continue
            if getattr(memory, "embedding_provider", None) or getattr(memory, "embedding_model", None):
                continue
            memory.embedding_provider = normalized_provider
            memory.embedding_model = normalized_model
            updated += 1

        if updated:
            self.save()
        return updated

    def load(self):
        """JSON 파일에서 기억 로드"""
        try:
            data = load_json_data(self.memory_file, encoding="utf-8-sig")
            raw_entries = data.get('memories', [])
            if not isinstance(raw_entries, list):
                raw_entries = []

            self.memories = []
            needs_persist = False
            for raw_entry in raw_entries:
                entry = MemoryEntry.from_dict(raw_entry if isinstance(raw_entry, dict) else {})
                self.memories.append(entry)
                if self._entry_needs_persisted_migration(raw_entry, entry):
                    needs_persist = True
            
            print(f"[Memory] {len(self.memories)}개 기억 로드 완료")
            if needs_persist and self.memory_file.exists():
                print("[Memory] 레거시 기억 스키마를 최신 형식으로 저장합니다.")
                self.save()
            
        except Exception as e:
            if self.memory_file.exists():
                print(f"[Memory] 로드 실패: {e}")
            else:
                print("[Memory] 기억 파일 없음. 새로 생성합니다.")
            self.memories = []

    def _entry_needs_persisted_migration(
        self,
        raw_entry,
        normalized_entry: MemoryEntry | None = None,
    ) -> bool:
        """레거시 항목인지 확인해 최신 스키마로 재저장이 필요한지 판단한다."""
        if not isinstance(raw_entry, dict):
            return True

        try:
            schema_version = int(raw_entry.get("schema_version", 0))
        except (TypeError, ValueError):
            schema_version = 0

        if schema_version < CURRENT_MEMORY_SCHEMA_VERSION:
            return True

        if any(field_name not in raw_entry for field_name in _MIGRATED_MEMORY_REQUIRED_FIELDS):
            return True

        entry = normalized_entry or MemoryEntry.from_dict(raw_entry)
        canonical = entry.to_dict()
        return any(
            raw_entry.get(field_name) != canonical.get(field_name)
            for field_name in _MIGRATED_MEMORY_REQUIRED_FIELDS
        )
    
    def save(self) -> bool:
        """JSON 파일에 기억 저장"""
        try:
            data = {
                'memories': [memory.to_dict() for memory in self.memories],
                'last_updated': datetime.now().isoformat()
            }

            save_json_data(
                self.memory_file,
                data,
                encoding="utf-8",
                indent=2,
                ensure_ascii=False,
            )
            
            print(f"[Memory] {len(self.memories)}개 기억 저장 완료")
            return True
            
        except Exception:
            print("[Memory] 저장 실패: memory_save_failed")
            return False
    
    async def add_summary(
        self,
        summary: str,
        original_messages: List[str],
        is_important: bool = False,
        tags: Optional[List[str]] = None,
        source: str = "chat",
        memory_type: str = "general",
        importance_reason: Optional[str] = None,
        confidence: Optional[float] = None,
        entity_names: Optional[List[str]] = None,
        aliases: Optional[List[str]] = None,
        trigger_terms: Optional[List[str]] = None,
        *,
        before_commit=None,
    ) -> MemoryEntry:
        """
        새 요약 추가
        
        Args:
            summary: 요약 텍스트
            original_messages: 원본 메시지 리스트
            is_important: 중요 여부
            tags: 태그 리스트
            source: 기억 출처
            memory_type: 기억 유형
            importance_reason: 중요도 이유
            confidence: 기억 신뢰도
            entity_names: 연관 엔티티 이름 목록
            aliases: 기억을 다르게 부를 수 있는 별칭 목록
            trigger_terms: 기억 활성화에 사용할 짧은 키워드 목록
            
        Returns:
            생성된 MemoryEntry
        """
        # 임베딩 생성
        embedding = None
        embedding_provider = None
        embedding_model = None
        if self.embedding_generator:
            try:
                embedding = await self.embedding_generator.embed(summary)
                embedding_provider, embedding_model = self._current_embedding_source()
                print(f"[Memory] 임베딩 생성 완료 (차원: {len(embedding)})")
            except Exception as e:
                print(f"[Memory] 임베딩 생성 실패: {e}")
        
        # 기억 항목 생성
        memory = create_memory_entry(
            summary=summary,
            original_messages=original_messages,
            is_important=is_important,
            embedding=embedding,
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            tags=tags,
            source=source,
            memory_type=memory_type,
            importance_reason=importance_reason,
            confidence=confidence,
            entity_names=entity_names,
            aliases=aliases,
            trigger_terms=trigger_terms,
        )
        
        if before_commit is not None:
            before_commit()
        self.memories.append(memory)
        if self.save() is not True:
            if self.memories and self.memories[-1] is memory:
                self.memories.pop()
            else:
                self.memories = [item for item in self.memories if item is not memory]
            raise RuntimeError("memory_save_failed")
        
        print(f"[Memory] 새 기억 추가: {summary[:50]}...")
        return memory
    
    async def find_similar(
        self,
        query: str,
        top_k: int = 3,
        min_similarity: float = 0.5,
        *,
        mark_retrieved: bool = True,
        query_cache=None,
    ) -> List[Tuple[MemoryEntry, float]]:
        """
        유사 기억 검색
        
        Args:
            query: 검색 쿼리
            top_k: 상위 k개 반환
            min_similarity: 최소 유사도 임계값
            
        Returns:
            (MemoryEntry, 유사도) 튜플 리스트
        """
        ranked = await self._rank_similar_memories(
            query,
            top_k=top_k,
            min_similarity=min_similarity,
            **({"query_cache": query_cache} if query_cache is not None else {}),
        )
        result = [(memory, final_score) for memory, final_score, _ in ranked]
        if mark_retrieved:
            self._mark_memories_retrieved([memory for memory, _ in result])

        if result:
            print(f"[Memory] 유사 기억 {len(result)}개 찾음 (임계값: {min_similarity})")
            for memory, sim in result:
                print(f"  - [{sim:.3f}] {memory.summary[:50]}...")
        return result

    async def regenerate_embeddings(self) -> dict[str, int]:
        """현재 임베딩 생성기로 모든 메모리 요약 임베딩을 다시 만든다."""
        result = {
            "total": len(self.memories),
            "updated": 0,
            "failed": 0,
            "skipped": 0,
        }
        if not self.embedding_generator:
            result["skipped"] = len(self.memories)
            return result

        current_provider, current_model = self._current_embedding_source()
        updated = False
        for memory in self.memories:
            summary = str(getattr(memory, "summary", "") or "").strip()
            if not summary:
                result["skipped"] += 1
                continue
            try:
                memory.embedding = await self.embedding_generator.embed(summary)
                memory.embedding_provider = current_provider
                memory.embedding_model = current_model
                result["updated"] += 1
                updated = True
            except Exception as error:
                result["failed"] += 1
                print(f"[Memory] 임베딩 재생성 실패: {error}")

        if updated:
            self._raw_chunk_embedding_cache.clear()
            self.save()
        return result

    async def _rank_similar_memories(
        self,
        query: str,
        top_k: int = 3,
        min_similarity: float = 0.5,
        query_cache=None,
    ) -> List[Tuple[MemoryEntry, float, float]]:
        """기억 검색 후보를 최종 점수와 순수 유사도로 함께 반환한다."""
        if not self.embedding_generator:
            print("[Memory] 임베딩 생성기가 없어 검색 불가")
            return []
        
        # 임베딩이 있는 기억만 필터링
        memories_with_embedding = [
            m for m in self.memories if self._embedding_matches_current_source(m)
        ]
        
        if not memories_with_embedding:
            print("[Memory] 임베딩된 기억 없음")
            return []
        
        try:
            # 쿼리 임베딩
            query_embedding = (await query_cache.embed(self.embedding_generator, query) if query_cache is not None
                               else await self.embedding_generator.embed(query))
            query_memory_type = self._infer_query_memory_type(query)
            
            # 유사도 계산
            similarities = []
            max_similarity = 0.0
            
            for memory in memories_with_embedding:
                similarity = self.embedding_generator.cosine_similarity(
                    query_embedding,
                    memory.embedding
                )
                
                if similarity > max_similarity:
                    max_similarity = similarity
                
                if similarity >= min_similarity:
                    final_score = similarity + self._metadata_rank_bonus(memory, query_memory_type)
                    similarities.append((memory, final_score, similarity))
            
            # 디버깅: 최대 유사도 출력
            print(f"[Memory] 검색 쿼리: {query} max_similarity={max_similarity:.4f}")
            
            # 최종 점수 높은 순으로 정렬하고, 동점이면 기본 유사도를 우선한다.
            similarities.sort(key=lambda item: (item[1], item[2]), reverse=True)
            ranked = similarities[:top_k]

            if not ranked:
                print(f"[Memory] 임계값({min_similarity}) 이상의 유사 기억 없음 (최대: {max_similarity:.3f})")

            return ranked
            
        except Exception as e:
            print(f"[Memory] 검색 실패: {e}")
            return []

    async def find_activated(
        self,
        latest_query: str,
        recent_context: str = "",
        top_k: int = 3,
        min_similarity: float = 0.5,
        expand_hops: int = 1,
        *,
        mark_retrieved: bool = True,
        trace=None,
        trace_stage="activation",
        query_cache=None,
    ) -> List[MemoryActivationResult]:
        """유사도 위에 별칭/트리거/최근 대화 신호를 얹어 기억을 고른다."""
        max_results = max(0, int(top_k or 0))
        if max_results == 0:
            return []

        candidate_k = max(max_results * 3, max_results)
        similar_candidates = await self._rank_similar_memories(
            latest_query,
            top_k=candidate_k,
            min_similarity=min_similarity,
            **({"query_cache": query_cache} if query_cache is not None else {}),
        )
        direct_match_scores = self._direct_activation_match_scores(latest_query)
        ranked: list[MemoryActivationResult] = []
        raw_similarity_by_id = {
            str(getattr(memory, "id", "") or "").strip(): raw_similarity
            for memory, _, raw_similarity in similar_candidates
        }
        ranked_memory_ids: set[str] = set()
        for memory, _, raw_similarity in similar_candidates:
            memory_id = str(getattr(memory, "id", "") or "").strip()
            if memory_id:
                ranked_memory_ids.add(memory_id)
            ranked.append(
                self._build_activation_result(
                    memory=memory,
                    similarity_score=raw_similarity,
                    latest_query=latest_query,
                    recent_context=recent_context,
                    direct_match_score=direct_match_scores.get(memory_id, 0.0),
                )
            )
        direct_only_candidates = [
            (memory, score)
            for memory, score in self._direct_activation_candidates(direct_match_scores)
            if str(getattr(memory, "id", "") or "").strip() not in ranked_memory_ids
        ]
        for memory, direct_match_score in direct_only_candidates:
            ranked.append(
                self._build_activation_result(
                    memory=memory,
                    similarity_score=0.0,
                    latest_query=latest_query,
                    recent_context=recent_context,
                    direct_match_score=direct_match_score,
                )
            )

        if trace is not None:
            trace.candidates[trace_stage + "_pool"] = [item.memory.id for item in ranked]
        if not ranked:
            return []

        ranked.sort(key=lambda item: item.activation_score, reverse=True)
        selected = self._select_activation_results(
            ranked,
            latest_query=latest_query,
            recent_context=recent_context,
            max_results=max_results,
            expand_hops=expand_hops,
            raw_similarity_by_id=raw_similarity_by_id,
        )
        if trace is not None:
            selected_ids = {item.memory.id for item in selected}
            for item in ranked:
                if item.memory.id not in selected_ids:
                    trace.excluded[trace_stage + ":" + item.memory.id] = "selection_limit"
        if mark_retrieved:
            self._mark_activation_results_used(selected)

        if selected:
            print(f"[Memory] 활성화 기억 {len(selected)}개 찾음")
            for result in selected:
                print(
                    "  - "
                    f"[{result.activation_score:.3f}] "
                    f"{result.memory.summary[:50]}..."
                )
        else:
            print("[Memory] 활성화 기억 없음")

        return selected

    def _build_activation_result(
        self,
        memory: MemoryEntry,
        similarity_score: float,
        latest_query: str,
        recent_context: str,
        link_score: float = 0.0,
        direct_match_score: float = 0.0,
    ) -> MemoryActivationResult:
        """단일 기억의 활성화 점수와 근거를 계산한다."""
        activation_text = self._memory_activation_text(memory)
        keyword_score = self._keyword_overlap_score(latest_query, activation_text)
        recent_context_score = self._keyword_overlap_score(recent_context, activation_text)
        weight = self._activation_weight(memory)
        bounded_direct_match_score = max(0.0, min(1.0, float(direct_match_score)))
        activation_score = (
            (max(0.0, float(similarity_score)) * 0.64)
            + (bounded_direct_match_score * 0.42)
            + (keyword_score * 0.22)
            + (recent_context_score * 0.10)
            + (link_score * 0.04)
        ) * weight
        return MemoryActivationResult(
            memory=memory,
            activation_score=activation_score,
            similarity_score=float(similarity_score),
            keyword_score=keyword_score,
            recent_context_score=recent_context_score,
            link_score=link_score,
            direct_match_score=bounded_direct_match_score,
        )

    def _memory_activation_text(self, memory: MemoryEntry) -> str:
        """활성화 검색에 사용할 대표 텍스트를 모은다."""
        parts: list[str] = [
            str(getattr(memory, "summary", "") or ""),
            " ".join(getattr(memory, "tags", []) or []),
            " ".join(getattr(memory, "entity_names", []) or []),
            " ".join(getattr(memory, "aliases", []) or []),
            " ".join(getattr(memory, "trigger_terms", []) or []),
        ]
        for message in getattr(memory, "original_messages", []) or []:
            parts.append(str(getattr(message, "text", message) or ""))
        return "\n".join(part for part in parts if part)

    def _activation_weight(self, memory: MemoryEntry) -> float:
        """기억별 활성화 가중치를 안전한 범위로 제한한다."""
        try:
            return max(0.1, min(3.0, float(getattr(memory, "activation_weight", 1.0))))
        except (TypeError, ValueError):
            return 1.0

    def _select_activation_results(
        self,
        ranked: list[MemoryActivationResult],
        latest_query: str,
        recent_context: str,
        max_results: int,
        expand_hops: int,
        raw_similarity_by_id: dict[str, float],
    ) -> list[MemoryActivationResult]:
        """직접 후보와 연결 후보를 같은 점수 기준으로 고른다."""
        candidate_pool = list(ranked)
        if int(expand_hops or 0) > 0:
            for result in ranked:
                candidate_pool.extend(
                    self._expand_linked_activation_results(
                        result,
                        latest_query=latest_query,
                        recent_context=recent_context,
                        raw_similarity_by_id=raw_similarity_by_id,
                    )
                )

        candidate_pool.sort(key=lambda item: item.activation_score, reverse=True)
        selected: list[MemoryActivationResult] = []
        seen_ids: set[str] = set()

        for result in candidate_pool:
            memory_id = str(getattr(result.memory, "id", "") or "").strip()
            if memory_id and memory_id in seen_ids:
                continue
            if memory_id:
                seen_ids.add(memory_id)
            selected.append(result)
            if len(selected) >= max_results:
                break

        return selected

    def _expand_linked_activation_results(
        self,
        parent: MemoryActivationResult,
        latest_query: str,
        recent_context: str,
        raw_similarity_by_id: dict[str, float],
    ) -> list[MemoryActivationResult]:
        """선택된 기억의 1-hop 연결 기억을 활성화 결과로 변환한다."""
        linked_results: list[MemoryActivationResult] = []
        memory_by_id = self._memory_by_id()
        for linked_id in getattr(parent.memory, "linked_memory_ids", []) or []:
            linked_memory = memory_by_id.get(str(linked_id or "").strip())
            if linked_memory is None:
                continue
            if linked_memory.id == parent.memory.id:
                continue
            linked_memory_id = str(getattr(linked_memory, "id", "") or "").strip()
            link_score = max(0.0, min(1.0, parent.activation_score))
            direct_similarity = raw_similarity_by_id.get(linked_memory_id)
            relation_similarity = (
                direct_similarity
                if direct_similarity is not None
                else min(0.45, max(0.0, parent.similarity_score * 0.55))
            )
            linked_result = self._build_activation_result(
                memory=linked_memory,
                similarity_score=relation_similarity,
                latest_query=latest_query,
                recent_context=recent_context,
                link_score=link_score,
            )
            if (
                direct_similarity is None
                and linked_result.keyword_score <= 0.0
                and linked_result.recent_context_score <= 0.0
            ):
                continue
            linked_results.append(linked_result)
        return linked_results

    def _memory_by_id(self) -> dict[str, MemoryEntry]:
        """현재 로드된 기억을 id 기준으로 조회할 수 있게 만든다."""
        return {
            str(getattr(memory, "id", "") or "").strip(): memory
            for memory in self.memories
            if str(getattr(memory, "id", "") or "").strip()
        }

    def _mark_activation_results_used(self, results: list[MemoryActivationResult]):
        """실제로 주입 대상으로 선택된 기억만 사용 메타데이터를 갱신한다."""
        if not results:
            return

        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        for result in results:
            memory = result.memory
            memory.retrieval_count = int(memory.retrieval_count or 0) + 1
            memory.last_used_at = now_iso
            memory.last_activated_at = now_iso
        self.save()

    def _direct_activation_candidates(
        self,
        direct_match_scores: dict[str, float],
    ) -> list[tuple[MemoryEntry, float]]:
        """별칭/대상/트리거가 직접 맞은 기억 후보를 점수순으로 반환한다."""
        candidates: list[tuple[MemoryEntry, float]] = []
        for memory in self.memories:
            memory_id = str(getattr(memory, "id", "") or "").strip()
            score = direct_match_scores.get(memory_id, 0.0)
            if score <= 0.0:
                continue
            candidates.append((memory, score))
        candidates.sort(
            key=lambda item: (
                item[1],
                str(getattr(item[0], "timestamp", "") or ""),
            ),
            reverse=True,
        )
        return candidates

    def _direct_activation_match_scores(self, query: str) -> dict[str, float]:
        """현재 질문과 직접 맞는 별칭/대상/트리거 점수를 계산한다."""
        normalized_query = self._normalize_direct_match_text(query)
        compact_query = normalized_query.replace(" ", "")
        query_date_matches = self.date_query_parser.parse(query)
        if not compact_query and not query_date_matches:
            return {}

        scores: dict[str, float] = {}
        for memory in self.memories:
            memory_id = str(getattr(memory, "id", "") or "").strip()
            if not memory_id:
                continue

            alias_match_count = sum(
                1
                for term in getattr(memory, "aliases", []) or []
                if self._direct_phrase_matches(normalized_query, compact_query, term)
            )
            entity_match_count = sum(
                1
                for term in getattr(memory, "entity_names", []) or []
                if self._direct_phrase_matches(normalized_query, compact_query, term)
            )
            trigger_matches = [
                term
                for term in getattr(memory, "trigger_terms", []) or []
                if self._direct_phrase_matches(normalized_query, compact_query, term)
            ]

            score = 0.0
            if alias_match_count > 0:
                score = 1.0
            elif entity_match_count > 0:
                score = 0.62
            elif self._has_conservative_trigger_match(trigger_matches):
                score = min(0.85, 0.45 + (0.15 * len(trigger_matches)))

            score = max(score, self._date_direct_match_score(query_date_matches, memory))

            if score > 0.0:
                scores[memory_id] = score
        return scores

    def _normalize_direct_match_text(self, text: str) -> str:
        """직접 매칭용으로 대소문자와 구두점을 정규화한다."""
        normalized = re.sub(r"[^0-9a-z가-힣ぁ-ゖァ-ヺ一-龯々ー]+", " ", str(text or "").lower())
        return re.sub(r"\s+", " ", normalized).strip()

    def _direct_phrase_matches(
        self,
        normalized_query: str,
        compact_query: str,
        term: str,
    ) -> bool:
        """공백 차이를 허용해 짧은 별칭/트리거가 질문에 들어있는지 본다."""
        normalized_term = self._normalize_direct_match_text(term)
        compact_term = normalized_term.replace(" ", "")
        if len(compact_term) < 2:
            return False
        if re.search(r"[a-z0-9]", compact_term):
            return self._ascii_term_matches(normalized_query, normalized_term)
        if re.search(r"[ぁ-ゖァ-ヺ一-龯々ー]", compact_term):
            from .memory_recall import contains_entity
            return contains_entity(normalized_query, normalized_term)
        return normalized_term in normalized_query or compact_term in compact_query

    def _ascii_term_matches(self, normalized_query: str, normalized_term: str) -> bool:
        """영문/숫자 포함 용어는 다른 단어 내부 부분문자열로 보지 않는다."""
        term_tokens = normalized_term.split()
        if not term_tokens:
            return False
        query_tokens = normalized_query.split()
        if len(term_tokens) == 1:
            return term_tokens[0] in query_tokens
        window_size = len(term_tokens)
        return any(
            query_tokens[index : index + window_size] == term_tokens
            for index in range(0, len(query_tokens) - window_size + 1)
        )

    def _has_conservative_trigger_match(self, trigger_matches: list[str]) -> bool:
        """짧은 트리거 하나만으로 직접 후보가 되는 일을 막는다."""
        normalized_matches = [
            self._normalize_direct_match_text(term).replace(" ", "")
            for term in trigger_matches
        ]
        normalized_matches = [term for term in normalized_matches if len(term) >= 2]
        return (
            any(self._is_strong_single_trigger_term(term) for term in normalized_matches)
            or len(normalized_matches) >= 2
        )

    def _is_strong_single_trigger_term(self, normalized_term: str) -> bool:
        """단독 직접 후보가 될 만큼 구체적인 트리거인지 판단한다."""
        if re.fullmatch(r"[a-z0-9]+", normalized_term):
            return len(normalized_term) >= 3
        if re.fullmatch(r"[가-힣]+", normalized_term):
            return len(normalized_term) >= 3
        return len(normalized_term) >= 4

    def _date_direct_match_score(self, query_date_matches: list[DateQueryMatch], memory: MemoryEntry) -> float:
        """질문 날짜 범위와 기억 timestamp가 맞으면 직접 후보 점수를 준다."""
        if not query_date_matches:
            return 0.0
        memory_dates = self._memory_dates(memory)
        if not memory_dates:
            return 0.0

        has_exact_year_day = any(
            match.precision == "day" and match.has_year
            for match in query_date_matches
        )
        best_score = 0.0
        for memory_date in memory_dates:
            for query_match in query_date_matches:
                if not self._date_match_includes(query_match, memory_date):
                    continue
                best_score = max(best_score, self._date_match_precision_score(query_match))

        if has_exact_year_day and best_score < 0.72:
            return 0.0
        return best_score

    def _memory_dates(self, memory: MemoryEntry) -> set[date]:
        """기억 timestamp와 원문 메시지 timestamp에서 실제 날짜를 뽑는다."""
        dates: set[date] = set()
        parsed_memory_date = self._parse_date_from_timestamp(getattr(memory, "timestamp", None))
        if parsed_memory_date:
            dates.add(parsed_memory_date)
        for message in getattr(memory, "original_messages", []) or []:
            parsed_message_date = self._parse_date_from_timestamp(getattr(message, "timestamp", None))
            if parsed_message_date:
                dates.add(parsed_message_date)
        return dates

    def _parse_date_from_timestamp(self, value) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError:
            return None

    def _date_match_includes(self, query_match: DateQueryMatch, memory_date: date) -> bool:
        if query_match.has_year:
            return query_match.start <= memory_date <= query_match.end
        if query_match.precision == "day":
            return (
                memory_date.month == query_match.start.month
                and memory_date.day == query_match.start.day
            )
        if query_match.precision in {"month", "month_part"}:
            return (
                memory_date.month == query_match.start.month
                and query_match.start.day <= memory_date.day <= query_match.end.day
            )
        return query_match.start <= memory_date <= query_match.end

    def _date_match_precision_score(self, query_match: DateQueryMatch) -> float:
        if query_match.precision == "day":
            return 0.72 if query_match.has_year else 0.58
        if query_match.precision == "week":
            return 0.50
        if query_match.precision == "month_part":
            return 0.48 if query_match.has_year else 0.44
        if query_match.precision == "month":
            return 0.46 if query_match.has_year else 0.40
        if query_match.precision == "season":
            return 0.35
        return 0.0

    def build_raw_chunks(self, memory: MemoryEntry, chunk_turns: int = 6) -> List[MemoryChunk]:
        """기억 원문에서 고정 길이 turn window chunk를 생성한다."""
        messages = list(getattr(memory, "original_messages", []) or [])
        if not messages:
            return []

        window_size = max(1, int(chunk_turns or 6))
        if len(messages) <= window_size:
            return [self._create_raw_chunk(memory, messages)]

        stride = max(1, window_size // 2)
        chunks: List[MemoryChunk] = []
        start_indexes = list(range(0, len(messages) - window_size + 1, stride))
        last_start = len(messages) - window_size
        if start_indexes[-1] != last_start:
            start_indexes.append(last_start)

        for start_index in start_indexes:
            chunk_messages = messages[start_index : start_index + window_size]
            chunks.append(self._create_raw_chunk(memory, chunk_messages))
        return chunks

    def _create_raw_chunk(self, memory: MemoryEntry, messages) -> MemoryChunk:
        """메시지 리스트를 raw chunk 객체로 변환한다."""
        chunk_messages = list(messages or [])
        start_turn_index = int(getattr(chunk_messages[0], "turn_index", 0)) if chunk_messages else 0
        end_turn_index = int(getattr(chunk_messages[-1], "turn_index", start_turn_index)) if chunk_messages else start_turn_index
        lines = []
        for message in chunk_messages:
            role = str(getattr(message, "role", "unknown") or "unknown").strip() or "unknown"
            text = str(getattr(message, "text", "") or "").strip()
            lines.append(f"[{role}] {text}")
        conversation_id = (
            str(getattr(chunk_messages[0], "conversation_id", "") or "").strip()
            if chunk_messages
            else str(getattr(memory, "conversation_id", "") or "").strip()
        )
        return MemoryChunk(
            memory_id=str(getattr(memory, "id", "") or "").strip(),
            conversation_id=conversation_id,
            start_turn_index=start_turn_index,
            end_turn_index=end_turn_index,
            text="\n".join(lines),
            messages=chunk_messages,
        )

    async def find_relevant_raw_chunks(
        self,
        latest_query: str,
        candidate_memories: List[Tuple[MemoryEntry, float]],
        recent_context: str = "",
        top_k: int = 2,
        chunk_turns: int = 6,
        *,
        supplemental_memories=None,
        recall_plan=None,
        trace=None,
        query_cache=None,
    ) -> List[Tuple[MemoryChunk, float, dict[str, float]]]:
        """후보 memory 안에서 최신 사용자 메시지 중심 raw chunk를 선별한다."""
        normalized_query = str(latest_query or "").strip()
        normalized_recent = str(recent_context or "").strip()
        supplemental_query = recall_plan.expanded_query if recall_plan else ""
        if not (normalized_query or normalized_recent):
            return []

        max_chunks = max(0, int(top_k or 0))
        if max_chunks == 0:
            return []

        all_chunks: list[tuple[MemoryChunk, float]] = []
        for memory, memory_score in candidate_memories:
            for chunk in self.build_raw_chunks(memory, chunk_turns=chunk_turns):
                all_chunks.append((chunk, float(memory_score)))

        # 첫 검색에서 누락된 대화는 강한 원문 단서로만 보완한다.
        # 전체 원문을 외부 임베딩에 보내지 않도록 후보 구간 수를 먼저 제한한다.
        candidate_ids = {memory.id for memory, _ in candidate_memories}
        fallback_chunks = []
        from .memory_recall import contains_entity
        def grounded_chunk(chunk):
            return recall_plan is not None and any(contains_entity(chunk.text, name)
                                                   for name in (recall_plan.entity_name, *recall_plan.aliases))
        for memory, memory_score in supplemental_memories or []:
            if memory.id in candidate_ids:
                continue
            for chunk in self.build_raw_chunks(memory, chunk_turns=chunk_turns):
                if grounded_chunk(chunk):
                    lexical_score = self._raw_recall_overlap(supplemental_query, chunk.text)
                    fallback_chunks.append((chunk, max(lexical_score, float(memory_score))))
        for memory in self.memories:
            if memory.id in candidate_ids:
                continue
            for chunk in self.build_raw_chunks(memory, chunk_turns=chunk_turns):
                lexical_score = self._raw_recall_overlap(normalized_query, chunk.text)
                if grounded_chunk(chunk):
                    lexical_score = max(lexical_score, self._raw_recall_overlap(supplemental_query, chunk.text))
                if lexical_score >= 0.35:
                    fallback_chunks.append((chunk, lexical_score))
        fallback_chunks.sort(key=lambda item: item[1], reverse=True)
        seen_chunks = {(chunk.memory_id, chunk.start_turn_index, chunk.end_turn_index) for chunk, _ in all_chunks}
        added = 0
        for chunk, score in fallback_chunks:
            identity = (chunk.memory_id, chunk.start_turn_index, chunk.end_turn_index)
            if identity in seen_chunks:
                continue
            all_chunks.append((chunk, score))
            seen_chunks.add(identity)
            added += 1
            if added >= max_chunks * 3:
                break

        if not all_chunks:
            return []

        def trace_id(chunk):
            return f"raw:{chunk.memory_id}:{chunk.start_turn_index}:{chunk.end_turn_index}"
        if trace is not None:
            trace.candidates["raw_before_embedding"] = [trace_id(chunk) for chunk, _ in all_chunks]
            for chunk, _ in fallback_chunks:
                if trace_id(chunk) not in trace.candidates["raw_before_embedding"]:
                    trace.excluded[trace_id(chunk)] = "extra_chunk_limit"

        query_embedding = None
        recent_embedding = None
        supplemental_embedding = None
        if self.embedding_generator and normalized_query:
            try:
                query_embedding = (await query_cache.embed(self.embedding_generator, normalized_query) if query_cache is not None
                                   else await self.embedding_generator.embed(normalized_query))
            except Exception as error:
                print(f"[Memory] 최신 메시지 chunk 검색 임베딩 실패: {error}")
        chunks = [chunk for chunk, _ in all_chunks]
        prepare_together = (
            query_cache is not None and bool(query_embedding)
            and getattr(self.embedding_generator, "supports_parallel_retrieval", False) is True
        )
        if prepare_together:
            await self._ensure_chunk_embeddings(
                chunks, query_cache=query_cache, recent=normalized_recent, dimension=len(query_embedding),
            )
        if self.embedding_generator and normalized_recent:
            try:
                recent_embedding = (await query_cache.embed(self.embedding_generator, normalized_recent) if query_cache is not None
                                    else await self.embedding_generator.embed(normalized_recent))
            except Exception as error:
                print(f"[Memory] 최근 문맥 chunk 검색 임베딩 실패: {error}")

        if not prepare_together:
            await self._ensure_chunk_embeddings(chunks)
        if self.embedding_generator and supplemental_query:
            try:
                supplemental_embedding = (await query_cache.embed(self.embedding_generator, supplemental_query) if query_cache is not None
                                          else await self.embedding_generator.embed(supplemental_query))
            except Exception:
                supplemental_embedding = None

        ranked: list[tuple[MemoryChunk, float, dict[str, float]]] = []
        for chunk, memory_score in all_chunks:
            primary_similarity = self._cosine_if_available(query_embedding, chunk.embedding)
            support_similarity = self._cosine_if_available(recent_embedding, chunk.embedding)
            keyword_score = self._raw_recall_overlap(normalized_query, chunk.text)
            support_keyword_score = self._keyword_overlap_score(normalized_recent, chunk.text)
            temporal_score = self._temporal_overlap_score(normalized_query, chunk.text)
            memory_bonus = self._memory_score_bonus(memory_score)
            recency_bonus = self._chunk_recency_bonus(chunk)
            user_bonus = self._chunk_user_bonus(chunk)

            supplemental_similarity = self._cosine_if_available(supplemental_embedding, chunk.embedding) if grounded_chunk(chunk) else 0.0
            supplemental_keyword = self._raw_recall_overlap(supplemental_query, chunk.text) if grounded_chunk(chunk) else 0.0
            if primary_similarity < 0.35 and keyword_score < 0.2 and supplemental_similarity < 0.35 and supplemental_keyword < 0.2:
                if trace is not None:
                    trace.excluded[trace_id(chunk)] = "insufficient_query_evidence"
                continue

            final_score = (
                (max(primary_similarity, supplemental_similarity) * 0.52)
                + (support_similarity * 0.14)
                + (max(keyword_score, supplemental_keyword) * 0.14)
                + (support_keyword_score * 0.06)
                + (temporal_score * 0.05)
                + (memory_bonus * 0.05)
                + (recency_bonus * 0.02)
                + (user_bonus * 0.02)
            )
            ranked.append(
                (
                    chunk,
                    final_score,
                    {
                        "primary_similarity": primary_similarity,
                        "supplemental_similarity": supplemental_similarity,
                        "supplemental_keyword_score": supplemental_keyword,
                        "support_similarity": support_similarity,
                        "keyword_score": keyword_score,
                        "support_keyword_score": support_keyword_score,
                        "temporal_score": temporal_score,
                        "memory_bonus": memory_bonus,
                        "recency_bonus": recency_bonus,
                        "user_bonus": user_bonus,
                    },
                )
            )

        ranked.sort(key=lambda item: item[1], reverse=True)

        selected: list[tuple[MemoryChunk, float, dict[str, float]]] = []
        for chunk, score, meta in ranked:
            if any(self._chunks_overlap(chunk, existing_chunk) for existing_chunk, _, _ in selected):
                if trace is not None:
                    trace.excluded[trace_id(chunk)] = "overlapping_chunk"
                continue
            selected.append((chunk, score, meta))
            if len(selected) >= max_chunks:
                break

        if trace is not None:
            selected_ids = {trace_id(chunk) for chunk, _, _ in selected}
            for chunk, _, _ in ranked:
                if trace_id(chunk) not in selected_ids:
                    trace.excluded.setdefault(trace_id(chunk), "selection_limit")

        return selected

    def _raw_recall_overlap(self, query: str, text: str) -> float:
        """질의와 원문에서 실제로 경계가 일치하는 단어의 비율을 구한다."""
        terms = {}
        for word in self._tokenize_overlap_text(query):
            parts = _knowledge_tokens(word)
            if len(parts) > 1:
                # 붙여 쓴 문장 전체와 분리된 단어를 분모에 중복해서 세지 않는다.
                parts.discard(word)
            for part in parts:
                stem = _RAW_KO_PARTICLE.sub("", part)
                if part not in _RAW_STOP_WORDS and stem not in _RAW_STOP_WORDS and not _RAW_JA_FUNCTION_WORD.fullmatch(part):
                    terms[part] = stem
        if not terms:
            return 0.0

        words = _knowledge_tokens(text)
        # 한글에 붙은 영단어도 영문자와 숫자의 연속 구간 전체가 같으면 일치한다.
        english = {stem for stem in terms.values() if stem.isascii() and not stem.isdigit()}
        if english:
            words.update(english.intersection(re.findall(r"[a-z0-9]+", (text or "").lower())))
        stems = {_RAW_KO_PARTICLE.sub("", word) for word in words}
        # 명사 뒤의 서술격 어미까지 단어 전체가 맞아야 하며, 복합어 앞부분은 일치하지 않는다.
        stems.update(word[:-len(ending)] for word in words if word.endswith(("다", "요"))
                     for ending in ("다", "이다", "입니다", "예요", "이에요") if word.endswith(ending))
        hits = []
        for word, stem in terms.items():
            # 원형도 비교해야 마지막 음절이 조사와 같은 명사를 보존할 수 있다.
            if word in stems:
                hits.append(word)
            elif stem in words or stem in stems:
                hits.append(stem)
            elif re.search(r"[ぁ-ゖ]", word) and re.search(r"[ァ-ヺ一-龯々]", word):
                # 한 글자씩 섞인 이름은 문자군으로 나뉘지 않아 온전한 이름의 경계를 확인한다.
                from .memory_recall import contains_entity
                if contains_entity(text, word):
                    hits.append(word)
        if not hits:
            return 0.0
        matches = set(hits)
        if len(matches) == 1:
            term = next(iter(matches))
            if len(term) < 3 and not re.search(r"[ぁ-ゖァ-ヺ一-龯々ー]", term):
                # 두 음절 명사 하나라면 질의에서 그 대상을 직접 한정했을 때만 인정한다.
                if not (re.fullmatch(r"[가-힣]{2}", term) and any(term + p in terms for p in ("도", "만", "부터", "까지"))):
                    return 0.0
        score = len(hits) / len(terms)
        english_hits = matches & english
        if len(english_hits) >= 2 and score < 1.0:
            phrases = set(_raw_english_phrases(query, english_hits))
            common = phrases.intersection(_raw_english_phrases(text, english_hits))
            # 가장 긴 공통 구절에서 확인된 인접 관계만 한 번씩 추가 근거로 센다.
            links = max((len(phrase) - 1 for phrase in common), default=0)
            score = min(1.0, (len(hits) + links) / len(terms))
        if any(re.fullmatch(r"(?=.*[a-z])(?=.*[0-9])[a-z0-9]{3,}", term) for term in matches):
            return max(0.7, score)
        return score

    async def _fetch_retrieval_embeddings(self, chunks, uncached_texts, queries, query_cache, dimension):
        """최대 두 질의와 원문 한 배치를 독립적으로 실행하고, 검증 뒤에만 결과를 공개한다."""
        from .experience_memory import memory_revision

        generator = self.embedding_generator
        source = self._current_embedding_source()
        ids = {chunk.memory_id for chunk in chunks}

        def revisions():
            return {m.id: (id(m), memory_revision(m)) for m in self.memories if m.id in ids}

        before = revisions()
        if before.keys() != ids:
            raise MemorySearchChanged
        calls = [generator.embed(text) for text in queries]
        if uncached_texts:
            calls.append(generator.embed_batch(uncached_texts))
        if len(calls) == 1:
            try:
                results = [await calls[0]]
            except Exception:
                results = [None]
        else:
            results = await asyncio.gather(*calls, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException) and not isinstance(result, Exception):
                    raise result
        if (self.embedding_generator is not generator or self._current_embedding_source() != source
                or before != revisions()):
            raise MemorySearchChanged

        def valid(vector):
            return (isinstance(vector, list) and (dimension is None or len(vector) == dimension)
                    and all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector))

        for text, vector in zip(queries, results[:len(queries)], strict=True):
            query_cache.prepare(generator, text, vector if valid(vector) else None)
        if uncached_texts:
            batch = results[-1]
            if isinstance(batch, list) and len(batch) == len(uncached_texts) and all(map(valid, batch)):
                return batch
        return []

    async def _ensure_chunk_embeddings(self, chunks: List[MemoryChunk], *, query_cache=None, recent="", dimension=None):
        """아직 임베딩이 없는 raw chunk만 lazy 생성해서 캐시에 저장한다."""
        if not self.embedding_generator:
            return

        uncached_chunks: list[MemoryChunk] = []
        uncached_texts: list[str] = []
        uncached_keys: list[tuple] = []
        for chunk in chunks:
            cache_key = self._raw_chunk_cache_key(chunk)
            cached_embedding = self._raw_chunk_embedding_cache.get(cache_key)
            if cached_embedding is not None:
                chunk.embedding = cached_embedding
                continue
            uncached_chunks.append(chunk)
            uncached_texts.append(chunk.text)
            uncached_keys.append(cache_key)

        queries = query_cache.pending_queries(self.embedding_generator, recent) if query_cache else []
        if not uncached_chunks and not queries:
            return
        if getattr(self.embedding_generator, "supports_parallel_retrieval", False) is True:
            # 경험 검색의 마지막 원문 요청도 대기 중에 삭제된 기억을 되살리지 않도록 검사한다.
            embeddings = await self._fetch_retrieval_embeddings(chunks, uncached_texts, queries, query_cache, dimension)
            if not uncached_chunks:
                return
        else:
            try:
                if hasattr(self.embedding_generator, "embed_batch"):
                    embeddings = await self.embedding_generator.embed_batch(uncached_texts)
                else:
                    embeddings = []
                    for text in uncached_texts:
                        embeddings.append(await self.embedding_generator.embed(text))
            except Exception as error:
                print(f"[Memory] raw chunk 임베딩 생성 실패: {error}")
                return

        if len(embeddings) != len(uncached_chunks) or any(not vector for vector in embeddings):
            print("[Memory] raw chunk 임베딩 배치가 불완전해 캐시에 저장하지 않습니다.")
            return
        if len({len(vector) for vector in embeddings}) != 1:
            print("[Memory] raw chunk 임베딩 차원이 일치하지 않습니다.")
            return
        # 대기 중 제공자가 바뀌면 이전 응답을 새 제공자의 캐시에 넣지 않는다.
        if any(key[:2] != self._current_embedding_source() for key in uncached_keys):
            return
        for chunk, embedding, cache_key in zip(uncached_chunks, embeddings, uncached_keys):
            chunk.embedding = embedding
            self._raw_chunk_embedding_cache[cache_key] = embedding

    def _raw_chunk_cache_key(self, chunk: MemoryChunk) -> tuple:
        """raw chunk 캐시 키를 만든다."""
        return (
            *self._current_embedding_source(),
            str(chunk.memory_id or "").strip(),
            int(chunk.start_turn_index),
            int(chunk.end_turn_index),
            str(chunk.text or ""),
        )

    def _cosine_if_available(self, vec1: List[float] | None, vec2: List[float] | None) -> float:
        """벡터가 모두 있을 때만 코사인 유사도를 계산한다."""
        if not vec1 or not vec2 or not self.embedding_generator:
            return 0.0
        try:
            return float(self.embedding_generator.cosine_similarity(vec1, vec2))
        except Exception:
            return 0.0

    def _keyword_overlap_score(self, query: str, text: str) -> float:
        """질의와 chunk 사이의 단순 키워드 겹침 비율을 계산한다."""
        query_tokens = self._tokenize_overlap_text(query)
        text_tokens = self._tokenize_overlap_text(text)
        if not query_tokens or not text_tokens:
            return 0.0
        overlap = query_tokens.intersection(text_tokens)
        return len(overlap) / len(query_tokens)

    def _tokenize_overlap_text(self, text: str) -> set[str]:
        """겹침 계산용 간단 토큰화."""
        tokens = re.findall(r"[0-9A-Za-z가-힣ぁ-ゖァ-ヺ一-龯々ー]+", str(text or "").lower())
        return {token for token in tokens if len(token) >= 2}

    def _temporal_overlap_score(self, query: str, text: str) -> float:
        """날짜/시간/숫자 토큰이 겹치면 작은 보정치를 준다."""
        query_tokens = self._extract_temporal_tokens(query)
        text_tokens = self._extract_temporal_tokens(text)
        if not query_tokens or not text_tokens:
            return 0.0
        overlap = query_tokens.intersection(text_tokens)
        return len(overlap) / len(query_tokens)

    def _extract_temporal_tokens(self, text: str) -> set[str]:
        """시간성 토큰만 추출한다."""
        normalized = str(text or "").lower()
        keyword_tokens = set(
            re.findall(
                r"(오늘|내일|모레|어제|주말|월요일|화요일|수요일|목요일|금요일|토요일|일요일|오전|오후|새벽|밤)",
                normalized,
            )
        )
        numeric_tokens = set(re.findall(r"\b\d{1,4}\b", normalized))
        return keyword_tokens.union(numeric_tokens)

    def _memory_score_bonus(self, memory_score: float) -> float:
        """후보 summary 검색 점수를 작은 보정치로 정규화한다."""
        return max(0.0, min(1.0, float(memory_score) / 1.5))

    def _chunk_recency_bonus(self, chunk: MemoryChunk) -> float:
        """같은 기억 안에서는 더 뒤쪽 turn window에 약한 가산점을 준다."""
        if not chunk.messages:
            return 0.0
        window_size = max(1, len(chunk.messages))
        end_turn = int(getattr(chunk.messages[-1], "turn_index", chunk.end_turn_index))
        return end_turn / max(1, end_turn + window_size)

    def _chunk_user_bonus(self, chunk: MemoryChunk) -> float:
        """사용자 발화가 포함된 chunk에 작은 가산점을 준다."""
        if any(str(getattr(message, "role", "")).strip() == "user" for message in chunk.messages):
            return 1.0
        return 0.0

    def _chunks_overlap(self, left: MemoryChunk, right: MemoryChunk) -> bool:
        """같은 memory 안에서 turn 구간이 겹치면 중복 chunk로 본다."""
        if left.memory_id != right.memory_id:
            return False
        return not (
            left.end_turn_index < right.start_turn_index
            or right.end_turn_index < left.start_turn_index
        )

    def _infer_query_memory_type(self, query: str) -> str:
        """검색 질의에서 대략적인 기억 유형을 추정한다."""
        normalized = str(query or "").strip().lower()
        if not normalized:
            return "general"

        for memory_type, patterns in _QUERY_TYPE_PATTERNS.items():
            if any(pattern.lower() in normalized for pattern in patterns):
                return memory_type
        return "general"

    def _metadata_rank_bonus(self, memory: MemoryEntry, query_memory_type: str) -> float:
        """메타데이터 기반의 작은 보정 점수를 계산한다."""
        bonus = 0.0

        try:
            confidence = float(memory.confidence)
        except (TypeError, ValueError):
            confidence = 0.5
        bonus += max(0.0, min(confidence, 1.0) - 0.5) * 0.2

        if memory.is_important:
            bonus += 0.04

        memory_type = str(memory.memory_type or "general").strip().lower() or "general"
        if query_memory_type != "general":
            if memory_type == query_memory_type:
                bonus += 0.06
            elif {memory_type, query_memory_type} == {"event", "promise"}:
                bonus += 0.03

        last_used_at = self._parse_iso_datetime(memory.last_used_at)
        if last_used_at is not None:
            now = datetime.now(last_used_at.tzinfo) if last_used_at.tzinfo else datetime.now()
            age_seconds = max(0.0, (now - last_used_at).total_seconds())
            if age_seconds <= 7 * 24 * 60 * 60:
                bonus += 0.02
            elif age_seconds <= 30 * 24 * 60 * 60:
                bonus += 0.01

        return bonus

    def _parse_iso_datetime(self, value: str | None) -> datetime | None:
        """ISO 날짜 문자열을 안전하게 파싱한다."""
        text = str(value or "").strip()
        if not text:
            return None

        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None

    def record_context_usage(self, memory_ids, activated_ids=(), request_id=None) -> bool:
        """최종 입력에 사용한 기억만 요청당 한 번 기록한다."""
        requests = getattr(self, "_context_usage_requests", [])
        if request_id and request_id in requests:
            return True
        ids = set(memory_ids)
        activated = set(activated_ids) & ids
        memories = [memory for memory in self.memories if memory.id in ids]
        if not memories:
            return True
        previous = [(memory, memory.retrieval_count, memory.last_used_at, memory.last_activated_at) for memory in memories]
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        for memory in memories:
            memory.retrieval_count = int(memory.retrieval_count or 0) + 1
            memory.last_used_at = now
            if memory.id in activated:
                memory.last_activated_at = now
        try:
            persisted = self.save() is True
        except Exception:
            persisted = False
        if not persisted:
            for memory, count, used, activated_at in previous:
                memory.retrieval_count, memory.last_used_at, memory.last_activated_at = count, used, activated_at
            return False
        if request_id:
            self._context_usage_requests = [*requests, request_id][-128:]
        return True

    def _mark_memories_retrieved(self, memories: List[MemoryEntry]):
        """실제로 사용된 기억의 회수 메타데이터를 갱신한다."""
        if not memories:
            return

        updated = False
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        for memory in memories:
            memory.retrieval_count = int(memory.retrieval_count or 0) + 1
            memory.last_used_at = now_iso
            updated = True

        if updated:
            self.save()
    
    def get_recent(self, count: int = 5) -> List[MemoryEntry]:
        """
        최근 기억 반환
        
        Args:
            count: 반환할 개수
            
        Returns:
            최근 기억 리스트 (시간순)
        """
        # 시간순 정렬 (최신순)
        sorted_memories = sorted(
            self.memories,
            key=lambda m: m.timestamp,
            reverse=True
        )
        
        return sorted_memories[:count]
    
    def get_important(self) -> List[MemoryEntry]:
        """
        중요 기억 반환
        
        Returns:
            중요 표시된 기억 리스트
        """
        return [m for m in self.memories if m.is_important]
    
    def set_important(self, memory_id: str, is_important: bool):
        """
        기억의 중요도 설정
        
        Args:
            memory_id: 기억 ID
            is_important: 중요 여부
        """
        for memory in self.memories:
            if memory.id == memory_id:
                memory.is_important = is_important
                self.save()
                print(f"[Memory] 중요도 변경: {memory.summary[:50]}... -> {is_important}")
                return
        
        print(f"[Memory] ID {memory_id} 기억을 찾을 수 없음")
    
    def delete(self, memory_id: str):
        """
        기억 삭제
        
        Args:
            memory_id: 기억 ID
        """
        original_count = len(self.memories)
        self.memories = [m for m in self.memories if m.id != memory_id]
        
        if len(self.memories) < original_count:
            self.save()
            print(f"[Memory] 기억 삭제됨: {memory_id}")
        else:
            print(f"[Memory] ID {memory_id} 기억을 찾을 수 없음")
    
    def clear(self):
        """모든 기억 삭제"""
        self.memories = []
        self.save()
        print("[Memory] 모든 기억 삭제됨")
    
    def get_stats(self) -> dict:
        """통계 반환"""
        total = len(self.memories)
        important = len(self.get_important())
        with_embedding = len([m for m in self.memories if m.embedding])
        
        return {
            'total': total,
            'important': important,
            'with_embedding': with_embedding
        }
