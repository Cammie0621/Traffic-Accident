from pathlib import Path
import json
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
import streamlit as st
from utils.data_cache import VIEW_PREFIX
from utils.data_columns import COLUMN_PROFILES

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "processed"
ACCIDENTS_PATH = DATA_DIR / "accidents.parquet"
PARTICIPANTS_PATH = DATA_DIR / "participants.parquet"


def _make_sample_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    """A 尚未提供正式資料前使用的 2021-2025 暫時小樣本。"""
    acc_cols = [
        "accident_id", "year", "city",
        "accident_type", "deaths", "injuries",
    ]
    acc_rows = [
        ("A001", 2021, "臺北市", "A2", 0, 2),
        ("A002", 2021, "新北市", "A1", 1, 1),
        ("A003", 2021, "桃園市", "A2", 0, 1),
        ("A004", 2022, "新北市", "A2", 0, 2),
        ("A005", 2022, "臺中市", "A1", 1, 0),
        ("A006", 2022, "高雄市", "A2", 0, 1),
        ("A007", 2023, "臺北市", "A2", 0, 1),
        ("A008", 2023, "臺中市", "A2", 0, 2),
        ("A009", 2023, "臺南市", "A2", 0, 1),
        ("A010", 2024, "桃園市", "A2", 0, 3),
        ("A011", 2024, "臺中市", "A2", 0, 1),
        ("A012", 2024, "高雄市", "A1", 1, 2),
        ("A013", 2025, "新北市", "A2", 0, 1),
        ("A014", 2025, "臺南市", "A1", 1, 1),
        ("A015", 2025, "高雄市", "A2", 0, 1),
    ]
    accidents = pd.DataFrame(acc_rows, columns=acc_cols)

    part_cols = ["accident_id", "vehicle_type", "age"]
    part_rows = [
        ("A001", "機車", 24),
        ("A001", "小客車", 45),
        ("A002", "機車", 68),
        ("A003", "小客車", 33),
        ("A004", "機車", 31),
        ("A005", "大貨車", 41),
        ("A006", "機車", 27),
        ("A007", "行人", 73),
        ("A008", "機車", 22),
        ("A009", "機車", 29),
        ("A010", "小客車", 52),
        ("A011", "機車", 19),
        ("A012", "機車", 35),
        ("A013", "小客車", 48),
        ("A014", "大貨車", 55),
        ("A015", "機車", 26),
    ]
    participants = pd.DataFrame(part_rows, columns=part_cols)
    return accidents, participants


def _signature(paths):
    return tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in paths if path.exists())


def _source_directory():
    for directory, mode in [(DATA_DIR, "processed"), (ROOT / "data" / "samples", "sample")]:
        paths = [directory / "accidents.parquet", directory / "participants.parquet"]
        if any(path.exists() for path in paths):
            if not all(path.exists() for path in paths):
                raise ValueError(f"事故表與當事者表必須一起提供：{directory}")
            return directory, mode
    return None, "mock"


@st.cache_data(max_entries=2, show_spinner=False)
def _validated_source(directory: str, signature: tuple):
    """Validate each source version using schemas and just the two ID columns."""
    folder = Path(directory)
    info = {}
    required = {
        "accidents": {"accident_id", "year", "city", "accident_type", "deaths", "injuries"},
        "participants": {"accident_id", "vehicle_type", "age"},
    }
    for name, columns in required.items():
        with pq.ParquetFile(folder / f"{name}.parquet") as parquet:
            pandas_metadata = parquet.schema_arrow.pandas_metadata or {}
            index_columns = {col for col in pandas_metadata.get("index_columns", []) if isinstance(col, str)}
            available = tuple(col for col in parquet.schema_arrow.names if col not in index_columns)
            info[name] = (available, parquet.metadata.num_rows)
        if not columns.issubset(available):
            raise ValueError("資料缺少網站必要欄位，請依資料字典重新執行前處理。")
    accident_ids = pq.read_table(folder / "accidents.parquet", columns=["accident_id"]).column(0)
    if pc.count_distinct(accident_ids, mode="all").as_py() != len(accident_ids):
        raise ValueError("事故表 ID 不唯一，已停止載入以避免重複計案。")
    participant_ids = pq.read_table(folder / "participants.parquet", columns=["accident_id"]).column(0)
    if len(participant_ids) > 0:
        if participant_ids.type != accident_ids.type:
            all_matched = bool(participant_ids.to_pandas().isin(accident_ids.to_pandas()).all())
        else:
            all_matched = bool(pc.all(pc.is_in(participant_ids, value_set=accident_ids)).as_py())
        if not all_matched:
            raise ValueError("當事者表含無法對應事故的紀錄。")
    return info


def _read_metadata(folder: Path, mode: str) -> dict:
    metadata_path = folder / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
    metadata["source_mode"] = mode
    return metadata


def _read_projection(path, columns, source_info):
    available, row_count = source_info
    if columns is None:
        return pd.read_parquet(path)
    selected = [column for column in columns if column in available]
    if not selected:
        # Keep len(frame) truthful for pages that only need row counts without reading payload.
        return pd.DataFrame(index=pd.RangeIndex(row_count), columns=[])
    return pd.read_parquet(path, columns=selected)


def load_data(*, profile: str = "full") -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    """Read page columns from processed tables, real samples, or the old mock.

    Cache keys include both file timestamps/sizes, so adding or rebuilding data
    switches away from the previous sample without a manual cache clear.
    Within a session the same read-only snapshot is reused, avoiding repeated
    unpickling of millions of rows. Each session reads its own column arrays;
    pages must copy working columns before editing loaded/filtered frames.
    The default retains the full-table API. Page profiles select Parquet columns
    at read time, preserving optional-field fallbacks and source row counts.
    Already loaded columns are shared read-only between page snapshots, so a new
    page only reads missing columns instead of copying/reloading overlapping data.
    """
    if profile not in COLUMN_PROFILES:
        raise ValueError(f"未知的資料欄位設定：{profile}")
    directory, mode = _source_directory()
    parquet_paths = [] if directory is None else [
        directory / name for name in ("accidents.parquet", "participants.parquet")
    ]
    paths = [] if directory is None else [*parquet_paths, directory / "metadata.json"]
    parquet_signature = _signature(parquet_paths)
    version = (str(directory), mode, _signature(paths))
    cached = st.session_state.get("_loaded_data")
    column_cache = st.session_state.get("_loaded_columns")
    if (cached is not None and cached[0] == version and isinstance(cached[1], dict)
            and column_cache is not None and column_cache[0] == version):
        snapshots = cached[1]
        stored_columns = column_cache[1]
        if profile in snapshots:
            return snapshots[profile]
    else:
        snapshots = {}
        stored_columns = {"accidents": {}, "participants": {}}
        # Data changes invalidate all page profiles and derived views together.
        for key in list(st.session_state):
            if key.startswith(VIEW_PREFIX):
                del st.session_state[key]
    if directory is None:
        accidents, participants = _make_sample_data()
        metadata = {"source_mode":"mock", "is_sample":True, "years":sorted(accidents["year"].unique().tolist())}
        acc_columns, part_columns = COLUMN_PROFILES[profile]
        if acc_columns is not None:
            accidents = accidents[[column for column in acc_columns if column in accidents]]
        if part_columns is not None:
            participants = participants[[column for column in part_columns if column in participants]]
        for frame in (accidents, participants):
            frame.attrs["metadata"] = metadata
            frame.attrs["_column_profile"] = profile
        result = (accidents, participants, True)
    else:
        info = _validated_source(str(directory), parquet_signature)
        requested = COLUMN_PROFILES[profile]
        names = ("accidents", "participants")
        needed = {
            name: tuple(info[name][0]) if columns is None else tuple(
                column for column in columns if column in info[name][0]
            )
            for name, columns in zip(names, requested)
        }
        missing = {
            name: tuple(column for column in needed[name] if column not in stored_columns[name])
            for name in names
        }
        for name in names:
            if missing[name]:
                chunk = _read_projection(directory / f"{name}.parquet", missing[name], info[name])
                stored_columns[name].update({column: chunk[column] for column in missing[name]})
        if snapshots:
            metadata = next(iter(snapshots.values()))[0].attrs["metadata"]
        else:
            metadata = _read_metadata(directory, mode)
        frames = []
        for name in names:
            if needed[name]:
                frame = pd.DataFrame({column: stored_columns[name][column] for column in needed[name]}, copy=False)
            else:
                frame = pd.DataFrame(index=pd.RangeIndex(info[name][1]), columns=[])
            frame.attrs["metadata"] = metadata
            frame.attrs["_source_version"] = (*version, profile)
            frame.attrs["_column_profile"] = profile
            frames.append(frame)
        result = (*frames, mode != "processed")
    snapshots[profile] = result
    st.session_state["_loaded_data"] = (version, snapshots)
    st.session_state["_loaded_columns"] = (version, stored_columns)
    return result
