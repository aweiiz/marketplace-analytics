from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from . import db, importer, service


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield


app = FastAPI(title="Управленческая аналитика", lifespan=lifespan)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Qty = Annotated[int, Field(gt=0, le=1_000_000)]
Price = Annotated[Decimal, Field(gt=0, max_digits=11, decimal_places=2)]
Cost = Annotated[Decimal, Field(ge=0, max_digits=11, decimal_places=2)]


def not_future(v: date) -> date:
    if v > date.today():
        raise ValueError("Дата не может быть в будущем")
    return v


PastDate = Annotated[date, AfterValidator(not_future)]


class Operation(BaseModel):
    date: PastDate
    product: Name
    qty: Qty


class PurchaseIn(Operation):
    unit_cost: Price


class SaleIn(Operation):
    marketplace: str
    unit_price: Price
    commission: Cost = Decimal(0)
    logistics: Cost = Decimal(0)
    ads: Cost = Decimal(0)


class ReturnIn(BaseModel):
    sale_id: int
    date: PastDate
    qty: Qty
    resellable: bool
    commission_refund: Cost = Decimal(0)
    logistics: Cost = Decimal(0)


class ListingIn(BaseModel):
    marketplace: str
    external_id: str
    product_id: int


@app.exception_handler(service.BusinessError)
def business_error(_: Request, exc: service.BusinessError):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.get("/api/report")
def get_report(date_from: date | None = None, date_to: date | None = None,
               product_id: int | None = None, marketplace: str | None = None):
    with db.connect() as con:
        data = service.report(con, date_from and date_from.isoformat(), date_to and date_to.isoformat(),
                              product_id, marketplace)
        return {**data, "sync": importer.status(con)}


@app.post("/api/purchases", status_code=201)
def post_purchase(body: PurchaseIn):
    with db.connect(write=True) as con:
        new_id = service.add_purchase(con, **{**body.model_dump(), "date": body.date.isoformat()})
        importer.apply_pending(con)  # поступление могло обеспечить отложенные продажи
        return {"id": new_id}


@app.post("/api/sales", status_code=201)
def post_sale(body: SaleIn):
    with db.connect(write=True) as con:
        return {"id": service.add_sale(con, **{**body.model_dump(), "date": body.date.isoformat()})}


@app.post("/api/returns", status_code=201)
def post_return(body: ReturnIn):
    with db.connect(write=True) as con:
        return {"id": service.add_return(con, **{**body.model_dump(), "date": body.date.isoformat()})}


@app.post("/api/sync")
def post_sync():
    """Загрузить данные площадок. В прототипе ответы API берутся из seed/api."""
    with db.connect(write=True) as con:
        return importer.sync(con)


@app.post("/api/listings", status_code=201)
def post_listing(body: ListingIn):
    with db.connect(write=True) as con:
        return importer.link(con, **body.model_dump())


@app.post("/api/reset", status_code=204)
def post_reset():
    db.reset_demo()


@app.get("/")
def index():
    return FileResponse(db.ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=db.ROOT / "static"), name="static")
