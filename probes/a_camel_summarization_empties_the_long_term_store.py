"""Where does retrieved evidence get lost in CAMEL's context path? Deterministic, no model, no network.

Real CAMEL classes; only the embedding (hashed words) and the summary text are stand-ins.
A: retrieval recall and evidence retention after ScoreBasedContextCreator, over several token limits.
B: what one automatic summarization in ChatAgent does to the long-term vector store.

Run: pip install qdrant-client "git+https://github.com/camel-ai/camel@<commit>", then python <this file> <commit> <result.json>
"""
import hashlib, json, os, re, sys, logging, warnings
os.environ.setdefault("OPENAI_API_KEY", "unused")
warnings.filterwarnings("ignore"); logging.disable(logging.WARNING)
from camel.agents import ChatAgent
from camel.embeddings import BaseEmbedding
from camel.memories import (ChatHistoryBlock, LongtermAgentMemory, MemoryRecord, ScoreBasedContextCreator, VectorDBBlock)
from camel.messages import BaseMessage
from camel.models import ModelFactory
from camel.storages import QdrantStorage
from camel.types import ModelPlatformType, ModelType, OpenAIBackendRole as R
from camel.utils import BaseTokenCounter

DIM, N = 512, 30


class Words(BaseEmbedding):
    def get_output_dim(self): return DIM
    def embed_list(self, objs, **kw):
        out = []
        for o in objs:
            v = [0.0] * DIM
            for w in set(re.findall(r"[a-z0-9]+", o.lower())):
                v[int(hashlib.sha256(w.encode()).hexdigest(), 16) % DIM] += 1.0
            out.append(v)
        return out


class Count(BaseTokenCounter):                       # 1 token per word, so the budget can be checked by hand
    def count_tokens_from_messages(self, messages): return sum(len(str(m.get("content") or "").split()) for m in messages)
    def encode(self, text): return list(range(len(text.split())))
    def decode(self, ids): return " ".join("w" for _ in ids)


def rec(text, t, role=R.USER):
    make = BaseMessage.make_user_message if role == R.USER else BaseMessage.make_assistant_message
    return MemoryRecord(message=make("x", text), role_at_backend=role, timestamp=float(t))


FACTS = [f"service{i} listens on port {7000 + i}" for i in range(N)]
ASK = [f"which port does service{i} use" for i in range(N)]
FILL = [f"note {j} " + " ".join(f"filler{j}x{w}" for w in range(48)) for j in range(20)]


def memory(limit, k):
    m = LongtermAgentMemory(ScoreBasedContextCreator(Count(), limit), ChatHistoryBlock(),
                            VectorDBBlock(QdrantStorage(vector_dim=DIM, collection_name="probe"), Words()), retrieve_limit=k)
    m.vector_db_block.write_records([rec(f, i) for i, f in enumerate(FACTS)])        # an earlier session
    m.chat_history_block.write_records([rec(f, 1000 + j, R.ASSISTANT) for j, f in enumerate(FILL)])
    return m


def assembly(limit, k):
    got = kept = over = self_hit = dup = 0; tokens = []
    for i in range(N):
        m = memory(limit, k)
        m.write_records([rec(ASK[i], 2000)])                                        # what a turn does
        top = [c.memory_record.message.content for c in m.vector_db_block.retrieve(m._current_topic, k)]
        msgs, n = m.get_context()
        texts = [x["content"] for x in msgs]
        got += FACTS[i] in top; kept += FACTS[i] in texts; over += n > limit
        self_hit += ASK[i] in top; dup += texts.count(ASK[i]) > 1; tokens.append(n)
    return dict(limit=limit, k=k, questions=N, retrieved=got, in_context=kept, over_limit=over,
                question_retrieved_as_memory=self_hit, question_twice_in_context=dup, tokens=[min(tokens), max(tokens)])


def summarization(threshold):
    """One agent, thirty stored facts, one turn. The threshold decides only whether summarization runs."""
    m = memory(4000, 3)
    model = ModelFactory.create(model_platform=ModelPlatformType.OPENAI, model_type=ModelType.STUB)
    a = ChatAgent("You are helpful.", model=model, memory=m, token_limit=4000, summarize_threshold=threshold)
    m.vector_db_block.write_records([rec(f, i) for i, f in enumerate(FACTS)])         # in case the agent reset it
    m.chat_history_block.write_records([rec(f, 1000 + j, R.ASSISTANT) for j, f in enumerate(FILL)])
    ran = []
    a.summarize = lambda *x, **y: (ran.append(1), {"summary": "[CONTEXT_SUMMARY] ports were discussed"})[1]
    type(a.model_backend).token_counter = property(lambda s: Count())
    m.write_records([rec(ASK[0], 2000)])
    find = lambda: sum(FACTS[i] in [c.memory_record.message.content for c in m.vector_db_block.retrieve(ASK[i], 3)] for i in range(N))
    before, held = find(), m.vector_db_block.storage.status().vector_count
    a._get_context_with_summarization()
    return dict(threshold=threshold, summarizations=len(ran), vectors_before=held,
                vectors_after=m.vector_db_block.storage.status().vector_count, facts_found_before=before, facts_found_after=find())


out = dict(camel=sys.argv[1],
           assembly=[assembly(b, k) for k in (1, 3) for b in (100, 500, 2000, 8000)],
           summarization=[summarization(t) for t in (100, 10)])
json.dump(out, open(sys.argv[2], "w"), indent=1)
for r in out["assembly"] + out["summarization"]: print(r)
