from __future__ import annotations

import time
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from .domain import StudioGraphState
from .providers import StructuredProvider


def build_graph(provider: StructuredProvider, persist: Callable[[str, StudioGraphState], None], checkpointer=None):
    async def supervisor(state: StudioGraphState) -> dict[str, Any]:
        return {}

    async def script_agent(state: StudioGraphState) -> dict[str, Any]:
        result = await provider.generate_script(state['brief'])
        persist('script_agent', {**state, 'current_node': 'script_agent', 'pending_approval': {'target_type': 'script', 'source_mode': provider.mode}, 'script_result': result})
        return {'current_node': 'script', 'pending_approval': {'target_type': 'script', 'source_mode': provider.mode}, 'completed_nodes': [*state.get('completed_nodes', []), 'script_agent'], 'script_result': result}

    async def design_agent(state: StudioGraphState) -> dict[str, Any]:
        result = await provider.generate_design(state['brief'], state.get('script_text', ''))
        persist('design_agent', {**state, 'current_node': 'design_agent', 'pending_approval': {'target_type': 'design', 'source_mode': provider.mode}, 'design_result': result})
        return {'current_node': 'design', 'pending_approval': {'target_type': 'design', 'source_mode': provider.mode}, 'completed_nodes': [*state.get('completed_nodes', []), 'design_agent'], 'design_result': result}

    async def storyboard_agent(state: StudioGraphState) -> dict[str, Any]:
        result = await provider.generate_storyboard(state['brief'], state.get('script_text', ''), state.get('design_result', {}))
        persist('storyboard_agent', {**state, 'current_node': 'storyboard_agent', 'storyboard_result': result})
        return {'current_node': 'qa', 'storyboard_result': result, 'completed_nodes': [*state.get('completed_nodes', []), 'storyboard_agent']}

    async def qa_agent(state: StudioGraphState) -> dict[str, Any]:
        shots = state.get('storyboard_result', {}).get('shots', [])
        errors = []
        if not shots: errors.append({'code': 'EMPTY_STORYBOARD', 'message': '分镜结果为空'})
        if any(int(shot.get('duration_sec', 0)) <= 0 for shot in shots): errors.append({'code': 'INVALID_DURATION', 'message': '分镜时长必须大于 0'})
        if errors:
            persist('qa_agent', {**state, 'current_node': 'qa', 'errors': errors})
            return {'current_node': 'storyboard', 'errors': errors}
        persist('qa_agent', {**state, 'current_node': 'storyboard', 'pending_approval': {'target_type': 'storyboard', 'source_mode': provider.mode}})
        return {'current_node': 'storyboard', 'pending_approval': {'target_type': 'storyboard', 'source_mode': provider.mode}, 'completed_nodes': [*state.get('completed_nodes', []), 'qa_agent'], 'errors': []}

    def route(state: StudioGraphState) -> str:
        if state.get('pending_approval') or state.get('errors'):
            return END
        return {'script': 'script_agent', 'design': 'design_agent', 'storyboard': 'storyboard_agent', 'qa': 'qa_agent', 'done': END}.get(state.get('current_node', 'script'), END)

    graph = StateGraph(StudioGraphState)
    graph.add_node('supervisor', supervisor)
    graph.add_node('script_agent', script_agent)
    graph.add_node('design_agent', design_agent)
    graph.add_node('storyboard_agent', storyboard_agent)
    graph.add_node('qa_agent', qa_agent)
    graph.add_edge(START, 'supervisor')
    graph.add_conditional_edges('supervisor', route)
    for node in ('script_agent', 'design_agent', 'storyboard_agent', 'qa_agent'):
        graph.add_edge(node, 'supervisor')
    return graph.compile(checkpointer=checkpointer)
