from pydantic import BaseModel, ConfigDict, Field

NODE_TYPES = {'brief':'创意 Brief', 'script':'剧本编排', 'art':'角色 / 风格', 'storyboard':'分镜规划', 'render':'视频生成'}
POSITIONS = {'brief':(35,300),'script':(290,95),'art':(290,380),'storyboard':(545,235),'render':(800,235)}
EDGES = [('brief','script'),('script','art'),('script','storyboard'),('art','storyboard'),('storyboard','render')]

class Position(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    x: float = Field(ge=-100000,le=100000)
    y: float = Field(ge=-100000,le=100000)

class Viewport(Position):
    zoom: float = Field(ge=0.2,le=3)

class LayoutUpdate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=0)
    positions: dict[str,Position] = Field(default_factory=dict,max_length=100)
    viewport: Viewport | None = None

def template(project_id):
    return {'id':'default','project_id':project_id,'schema_version':1,
            'definition_revision':1,'layout_revision':0,'mode':'production-template',
            'nodes':[{'id':key,'type':key,'position':{'x':xy[0],'y':xy[1]}} for key,xy in POSITIONS.items()],
            'edges':[{'id':a+'-'+b,'source':a,'target':b} for a,b in EDGES],
            'viewport':None}
