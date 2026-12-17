from fastapi import APIRouter

router = APIRouter(prefix="/archive")

@router.put("/orders/{order_id}")
async def revise(order_id: str):
    return {"id": order_id, "archived": True}
