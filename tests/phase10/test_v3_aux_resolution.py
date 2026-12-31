"""Phase 10 / Section 7A: V3 auxiliary store & multi-language resolution tests.

Covers all Section 7A positive fixtures and counterexamples across Python, TypeScript/JS,
Go, and Java, plus incremental transitive invalidation and atomic generation isolation.
"""

from __future__ import annotations

from pathlib import Path

from ontograph.api import SyncOptions, sync
from ontograph.snapshots import pin_snapshot
from ontograph.v3.aux_store import V3AuxIndex


def _index_and_open(repo: Path, cache_root: Path):
    sync(repo, SyncOptions(cache_dir=cache_root))
    return pin_snapshot(repo, cache_dir=cache_root)


def test_python_generic_mro_factory_property_and_counterexamples(tmp_path: Path) -> None:
    repo = tmp_path / "py_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "models.py").write_text(
        """
class Mixin:
    def apply_fields(self, data: dict) -> None:
        self.__init__(**data)

class Widget(Mixin):
    def __init__(self, name: str = "") -> None:
        self.name = name

class Gadget(Mixin):
    def __init__(self, label: str = "") -> None:
        self.label = label
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "repos.py").write_text(
        """
from typing import Generic, TypeVar
from models import Widget, Gadget

S = TypeVar("S")
M = TypeVar("M")

class BaseRepo(Generic[S, M]):
    def fetch_one(self, key: str) -> M | None:
        return None

    def patch_item(self, key: str, payload: dict) -> S:
        rec = self.fetch_one(key)
        return self.write_item(rec, payload)

    def write_item(self, rec: M, payload: dict) -> S:
        raise NotImplementedError

class ScopedRepo(BaseRepo[S, M]):
    pass

class WidgetRepo(ScopedRepo[dict, Widget]):
    def write_item(self, rec: Widget, payload: dict) -> dict:
        row = self.fetch_one("k")
        row.apply_fields(payload)
        return payload

class GadgetRepo(ScopedRepo[dict, Gadget]):
    def write_item(self, rec: Gadget, payload: dict) -> dict:
        row = self.fetch_one("k")
        row.apply_fields(payload)
        return payload

class Registry:
    @property
    def widgets(self) -> WidgetRepo:
        return WidgetRepo()

def build_registry():
    return Registry()
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "service.py").write_text(
        """
from functools import cached_property
from repos import build_registry, WidgetRepo
from models import Widget, Gadget

class WidgetService:
    def __init__(self) -> None:
        self.repo = build_registry().widgets

    def edit(self, key: str, payload: dict) -> dict:
        return self.repo.patch_item(key, payload)

class Controller:
    @cached_property
    def svc(self) -> WidgetService:
        return WidgetService()

    def handle_patch(self, key: str, payload: dict) -> dict:
        return self.svc.edit(key, payload)

class Counterexamples:
    def list_container(self, items: list[Widget]) -> None:
        items.apply_fields({})

    def union_target(self, target: Widget | Gadget) -> None:
        target.apply_fields({})

    def reassigned_var(self) -> None:
        x = Widget()
        x = Gadget()
        x.apply_fields({})

class A:
    def ping(self) -> None: pass
class B(A):
    def ping(self) -> None: pass
class C(A):
    def ping(self) -> None: pass
class Diamond(B, C):
    def ping(self) -> None:
        super().ping()
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with _index_and_open(repo, cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        # 1. Controller -> cached_property -> WidgetService -> factory().attr -> BaseRepo.patch_item
        ctrl = aux.find_symbol_refs("Controller.handle_patch")[0]
        c_calls = [b for b in aux.resolve_callsites_from(ctrl) if b.member_name == "edit"]
        assert c_calls and c_calls[0].status == "verified"
        assert c_calls[0].target_options[0].qualname == "WidgetService.edit"

        svc = c_calls[0].target_options[0]
        s_calls = [b for b in aux.resolve_callsites_from(svc) if b.member_name == "patch_item"]
        assert s_calls and s_calls[0].status == "verified"
        assert s_calls[0].resolved_receiver_type == "WidgetRepo"
        assert s_calls[0].target_options[0].qualname == "BaseRepo.patch_item"

        # 2. Same inherited BaseRepo.patch_item dispatches to WidgetRepo vs GadgetRepo cleanly!
        patch_sym = s_calls[0].target_options[0]
        w_calls = [
            b
            for b in aux.resolve_callsites_from(patch_sym, active_receiver="WidgetRepo")
            if b.member_name == "write_item"
        ]
        g_calls = [
            b
            for b in aux.resolve_callsites_from(patch_sym, active_receiver="GadgetRepo")
            if b.member_name == "write_item"
        ]
        assert w_calls and w_calls[0].target_options[0].qualname == "WidgetRepo.write_item"
        assert g_calls and g_calls[0].target_options[0].qualname == "GadgetRepo.write_item"

        # 3. Generic return Model | None -> Widget -> Mixin.apply_fields -> Widget.__init__
        w_write = w_calls[0].target_options[0]
        ww_calls = [
            b
            for b in aux.resolve_callsites_from(w_write, active_receiver="WidgetRepo")
            if b.member_name == "apply_fields"
        ]
        assert ww_calls and ww_calls[0].status == "verified"
        assert ww_calls[0].resolved_receiver_type == "Widget"
        assert ww_calls[0].target_options[0].qualname == "Mixin.apply_fields"

        mixin_fn = ww_calls[0].target_options[0]
        m_calls = [
            b
            for b in aux.resolve_callsites_from(mixin_fn, active_receiver="Widget")
            if b.member_name == "__init__"
        ]
        assert m_calls and m_calls[0].status == "verified"
        assert m_calls[0].target_options[0].qualname == "Widget.__init__"

        # 4. Counterexamples: container NOT unwrapped, union ambiguous, reassignment ambiguous,
        # diamond super() ambiguous!
        t_list, st_list, _ = aux.resolve_receiver_chain(
            "service.py", "Counterexamples.list_container", "items"
        )
        assert t_list == "list"
        # Attempting to dispatch on a container must NOT silently unwrap to Widget!
        list_calls = aux.resolve_callsites_from(
            aux.find_symbol_refs("Counterexamples.list_container")[0]
        )
        assert not any(
            b.member_name == "apply_fields" and b.status == "verified" for b in list_calls
        )

        _, st_union, _ = aux.resolve_receiver_chain(
            "service.py", "Counterexamples.union_target", "target"
        )
        assert st_union == "ambiguous"

        _, st_reas, _ = aux.resolve_receiver_chain(
            "service.py", "Counterexamples.reassigned_var", "x"
        )
        assert st_reas == "ambiguous"

        _, st_diam, _ = aux.resolve_receiver_chain("service.py", "Diamond.ping", "super")
        assert st_diam == "ambiguous"


def test_typescript_awaited_promise_callbacks_and_counterexamples(tmp_path: Path) -> None:
    repo = tmp_path / "ts_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "store.ts").write_text(
        """
export class ItemStore {
  save(id: string): boolean {
    return id.length > 0;
  }
}

export async function openStore(): Promise<ItemStore> {
  return new ItemStore();
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "reexport.ts").write_text(
        "export { ItemStore, openStore } from './store';\n",
        encoding="utf-8",
    )
    (repo / "dialog.tsx").write_text(
        """
import { ItemStore, openStore } from './reexport';

export class EditorService {
  store: ItemStore;
  constructor() {
    this.store = new ItemStore();
  }
  async goodFlow(): Promise<void> {
    const awaitedStore = await openStore();
    awaitedStore.save("a");
  }
  badUnawaitedFlow(): void {
    const rawPromise = openStore();
    rawPromise.save("b");
  }
}

export function EditDialog() {
  const canSave = () => true;
  const handleSubmit = async () => {
    await rpcClient.createRecord({});
  };
  return <button disabled={!canSave()} onClick={handleSubmit}>Save</button>;
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "handler.go").write_text(
        """
package api
import "context"
type Server struct{}
func (s *Server) CreateRecord(ctx context.Context, req *CreateRecordRequest) (*Record, error) {
    return nil, nil
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with _index_and_open(repo, cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        # Awaited Promise<ItemStore> unwraps to ItemStore!
        good = aux.find_symbol_refs("EditorService.goodFlow")[0]
        good_calls = [b for b in aux.resolve_callsites_from(good) if b.member_name == "save"]
        assert good_calls and good_calls[0].status == "verified"
        assert good_calls[0].target_options[0].qualname == "ItemStore.save"

        # Unawaited Promise<ItemStore> MUST NOT silently unwrap to ItemStore!
        bad = aux.find_symbol_refs("EditorService.badUnawaitedFlow")[0]
        bad_calls = [b for b in aux.resolve_callsites_from(bad) if b.member_name == "save"]
        assert not any(b.status == "verified" for b in bad_calls)

        # JSX callback & RPC bridge
        dlg = aux.find_symbol_refs("EditDialog")[0]
        dlg_calls = aux.resolve_callsites_from(dlg)
        assert any(b.member_name == "canSave" for b in dlg_calls)
        assert any(b.member_name == "handleSubmit" for b in dlg_calls)

        sub = aux.find_symbol_refs("EditDialog.handleSubmit")[0]
        protos = aux.find_protocol_bridges(sub)
        assert protos and protos[0].relation == "protocol_bridge"
        assert any(t.short_name == "CreateRecord" for t in protos[0].target_options)


def test_go_promotion_sibling_files_and_selector_ambiguity(tmp_path: Path) -> None:
    repo = tmp_path / "go_repo"
    cache = tmp_path / "cache"
    (repo / "pkg" / "auth").mkdir(parents=True)
    (repo / "pkg" / "svc").mkdir(parents=True)

    (repo / "pkg" / "auth" / "oauth.go").write_text(
        """
package auth
type Client struct{}
func NewClient(secret string) (*Client, error) {
    return &Client{}, nil
}
func (c *Client) Exchange(code string) (string, error) {
    return code, nil
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "svc" / "types.go").write_text(
        """
package svc
type BaseLogger struct{}
func (b *BaseLogger) Log(msg string) {}

type MixA struct{}
func (a *MixA) Conflict() {}

type MixB struct{}
func (b *MixB) Conflict() {}

type SafeService struct {
    *BaseLogger
}

type AmbiguousService struct {
    MixA
    MixB
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "svc" / "handlers.go").write_text(
        """
package svc
import "example.com/app/pkg/auth"

func (s *SafeService) Run(code string) error {
    s.Log("start")
    cli, err := auth.NewClient("sec")
    if err != nil {
        return err
    }
    _, _ = cli.Exchange(code)
    return nil
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with _index_and_open(repo, cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        # Single embedded promotion resolves verified
        targets, st, nt = aux.resolve_member_dispatch(
            "SafeService", "Log", context_file="pkg/svc/handlers.go"
        )
        assert st == "verified" and nt == "go_embedded_promoted_method"
        assert targets and targets[0].short_name == "Log"

        # Sibling-file method on same package receiver resolves verified
        t_run, st_run, _ = aux.resolve_member_dispatch(
            "SafeService", "Run", context_file="pkg/svc/types.go"
        )
        assert st_run == "verified" and t_run and t_run[0].file_path == "pkg/svc/handlers.go"

        # Go selector ambiguity when two embedded structs at same depth define Conflict()
        t_amb, st_amb, nt_amb = aux.resolve_member_dispatch(
            "AmbiguousService", "Conflict", context_file="pkg/svc/types.go"
        )
        assert st_amb == "ambiguous" and nt_amb == "go_ambiguous_promoted_selector"
        assert len(t_amb) == 2

        # Qualified import + tuple return (*Client, error) -> cli.Exchange
        calls = aux.resolve_callsites_from(t_run[0])
        assert any(
            b.member_name == "NewClient"
            and b.status == "verified"
            and b.target_options[0].file_path == "pkg/auth/oauth.go"
            for b in calls
        )
        assert any(
            b.member_name == "Exchange"
            and b.status == "verified"
            and b.target_options[0].file_path == "pkg/auth/oauth.go"
            for b in calls
        )


def test_java_generic_superclass_override_and_interface_ambiguity(tmp_path: Path) -> None:
    repo = tmp_path / "java_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "SingleRunner.java").write_text(
        """
public interface SingleRunner {
    void run();
}
public class OnlyRunner implements SingleRunner {
    @Override
    public void run() {}
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "MultiRunner.java").write_text(
        """
public interface MultiRunner {
    void execute();
}
public class AlphaRunner implements MultiRunner {
    @Override
    public void execute() {}
}
public class BetaRunner implements MultiRunner {
    @Override
    public void execute() {}
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (repo / "GenericDao.java").write_text(
        """
public class GenericDao<T> {
    public void persist(T item) {}
}
public class OrderDao extends GenericDao<String> {
    public void saveOrder(String s) {
        this.persist(s);
    }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    with _index_and_open(repo, cache) as snap, V3AuxIndex.open_for_snapshot(snap) as aux:
        t1, st1, nt1 = aux.resolve_member_dispatch("SingleRunner", "run")
        assert st1 == "verified" and nt1 == "java_unique_interface_impl"
        assert t1 and t1[0].qualname == "OnlyRunner.run"

        t2, st2, nt2 = aux.resolve_member_dispatch("MultiRunner", "execute")
        assert st2 == "ambiguous" and nt2 == "java_multiple_interface_impls"
        assert len(t2) == 2

        t3, st3, _ = aux.resolve_member_dispatch("OrderDao", "persist")
        assert st3 == "verified" and t3 and t3[0].qualname == "GenericDao.persist"


def test_incremental_invalidation_matches_fresh_rebuild_and_isolates_generations(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "inc_repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    (repo / "base.py").write_text(
        "class Base:\n    def old_op(self) -> None:\n        pass\n",
        encoding="utf-8",
    )
    (repo / "child.py").write_text(
        "from base import Base\nclass Child(Base):\n    def run(self) -> None:\n"
        "        self.old_op()\n",
        encoding="utf-8",
    )

    sync(repo, SyncOptions(cache_dir=cache))
    with pin_snapshot(repo, cache_dir=cache) as snap1:
        gen1 = snap1.generation
        with V3AuxIndex.open_for_snapshot(snap1) as aux1:
            t1, st1, _ = aux1.resolve_member_dispatch("Child", "old_op")
            assert st1 == "verified" and t1[0].qualname == "Base.old_op"

            # Modify base.py & child.py and sync generation 2 while snap1 is STILL open!
            (repo / "base.py").write_text(
                "class Base:\n    def new_op(self) -> None:\n        pass\n",
                encoding="utf-8",
            )
            (repo / "child.py").write_text(
                "from base import Base\nclass Child(Base):\n    def run(self) -> None:\n"
                "        self.new_op()\n",
                encoding="utf-8",
            )
            sync(repo, SyncOptions(cache_dir=cache))

            # Generation 1 handle MUST still see generation 1 consistently (no mixed generation)!
            t1_still, st1_still, _ = aux1.resolve_member_dispatch("Child", "old_op")
            assert st1_still == "verified" and t1_still[0].qualname == "Base.old_op"

    with pin_snapshot(repo, cache_dir=cache) as snap2:
        assert snap2.generation > gen1
        with V3AuxIndex.open_for_snapshot(snap2) as aux2_inc:
            t_old, st_old, _ = aux2_inc.resolve_member_dispatch("Child", "old_op")
            t_new, st_new, _ = aux2_inc.resolve_member_dispatch("Child", "new_op")
            assert st_old == "unresolved" and not t_old
            assert st_new == "verified" and t_new[0].qualname == "Base.new_op"
            inc_rows = aux2_inc.conn.execute(
                "SELECT file_path, qualname FROM v3_symbols_meta ORDER BY file_path, qualname"
            ).fetchall()

        with V3AuxIndex.open_for_snapshot(snap2, force_rebuild=True) as aux2_fresh:
            fresh_rows = aux2_fresh.conn.execute(
                "SELECT file_path, qualname FROM v3_symbols_meta ORDER BY file_path, qualname"
            ).fetchall()
            assert [tuple(r) for r in inc_rows] == [tuple(r) for r in fresh_rows]
