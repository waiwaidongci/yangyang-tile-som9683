"""Input contract for 马赛克拼花色样索引."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-tile-som'
TITLE = '马赛克拼花色样索引'
METHOD = '自组织映射'
TEAM = '青岚建材修缮站马赛克样品室，负责四类公共建筑供货留样'
WORKFLOW = '修缮员在仪器上读取色样 L*a*b*，靠三列排序找相近样片。排序使颜色邻近关系在跨列时断开，渐变带容易跳格，临时样没有可追溯的样品索引。'
DOWNSTREAM = '向拼花补料岗交接二维色图坐标、格点代表样片及需重新量色的边缘样。'
RESOURCE = 'mosaic-color-chips'
SAMPLE_FILE = 'mosaic-restock-m7.csv'
MIN_ROWS = 35


PRIMARY_OUTPUT = 'grid_cell'


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    lightness: float = Field(ge=0, le=100)
    green_red: float = Field(ge=-128, le=127)
    blue_yellow: float = Field(ge=-128, le=127)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    grid_side: int = Field(4, ge=3, le=6)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
