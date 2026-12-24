import pytest

from stockflow.compiler import compile_model
from stockflow.errors import ModelError
from stockflow.simulate import run
from stockflow.vensim import convert, convert_bytes, convert_file, decode

MDL = r"""{UTF-8}
Region: north, south ~~|
growth[Region]= 0.1, 0.2 ~ 1/Year ~ Growth by region |
People[Region]= INTEG ( births[Region], 100) ~ person ~|
births[Region]= growth[Region]*People[Region] ~ person/Year ~|
Total= SUM(People[Region!]) ~ person ~ Sum over \
	regions |
"Stock/Flow ratio"= IF THEN ELSE(Total>250 :AND: Time<>3, 1, 2)^2 ~ Dmnl ~|
Effect Table( [(0,0)-(2,1)],(0,0),(1,0.5),(2,1),(2,1)) ~ Dmnl ~|
Effect = Effect Table(Total/200) + WITH LOOKUP(Time, ([(0,0)-(9,9)],(0,0),(4,8))) ~~|
Rate {comment} = 0.5 ~ 1/Year [0,1,0.1] ~|
Tank= INTEG ( +fill-Drain Rate, 5) ~~|
fill = PULSE TRAIN(1, 1, 2, 9) ~~|
Drain Rate = Rate * Tank ~~|
Broken = GET XLS DATA('a.xls','s','A','B2') ~~|
Noise = RANDOM 0 1() ~~|
********************************************************
	.Control
********************************************************~
		Simulation Control Parameters
	|
FINAL TIME  = 4 ~ Year ~|
INITIAL TIME  = 0 ~ Year ~|
SAVEPER  = TIME STEP ~ Year ~|
TIME STEP  = 0.5 ~ Year ~|

\\\---/// Sketch information - do not modify anything except names
V300  Do not put anything below this section - it will be ignored
*View 1
10,1,Tank,543,99,53,27,3,3,0,0,0,0,0,0
10,2,"Stock/Flow ratio",100,395,53,27,3,3,0,0,0,0,0,0
///---\\\
:L<%^E!@
15:0,0,0,1,0,0
"""


def test_conversion():
    conversion = convert(MDL, "My Model")
    model = conversion.model
    assert model.name == "my-model"
    assert (model.time.stop, model.time.step, model.time.unit) == (4, 0.5, "Year")
    assert model.time.method == "rk4"
    assert model.stocks["tank"].inflows == ["fill"]
    assert model.stocks["tank"].outflows == ["drain_rate"]
    assert model.stocks["people"].inflows == ["births"]
    assert model.constants["rate"].range == [0, 1, 0.1]
    assert model.constants["growth"].value == [0.1, 0.2]
    assert model.auxiliaries["total"].doc == "Sum over regions"
    assert model.layout["tank"] == [543, 99]
    assert "stock_flow_ratio" in model.layout
    assert len(conversion.warnings) == 1
    assert "external file" in conversion.warnings[0]

    frame = run(compile_model(model)).frame
    assert frame["total"].iloc[0] == 200
    assert frame["stock_flow_ratio"].iloc[0] == 4
    assert frame["effect"].iloc[0] == 0.5
    assert frame["effect"][2.0] == pytest.approx(min(1, frame["total"][2.0] / 400) + 4)
    assert frame["noise"].between(0, 1).all()


def test_operator_precedence_is_kept():
    text = "a = 2 ~~| b = -a^2 + 12/a/3*2 - (1 - 2) ~~| FINAL TIME = 1 ~~| TIME STEP = 1 ~~|"
    frame = run(compile_model(convert(text, "m").model)).frame
    assert frame["b"].iloc[0] == -4 + 4 + 1


def test_binary_files_are_rejected():
    with pytest.raises(ModelError, match="binary"):
        convert_bytes(b"\x00\x01abc", "x.vmf")


def test_both_encodings_of_vensim_are_read(tmp_path):
    text = "población = 3 ~ persona ~|"
    assert decode(text.encode("utf-8-sig")) == decode(text.encode("cp1252")) == text
    path = tmp_path / "años.mdl"
    path.write_bytes(text.encode("cp1252"))
    model = convert_file(path).model
    assert model.name == "anos"
    assert model.constants["poblacion"].value == 3
    assert model.constants["poblacion"].label == "población"
