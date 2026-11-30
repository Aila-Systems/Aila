program RuntimeReference;

{$mode objfpc}
{$H+}

uses SysUtils;

type
  TKernel = (Reduction, Division, Sequential, Indirect);
  TCells = array of Int64;

function PrepareMemory(Size: Int64; Seed: Int64; out Cells, Offsets: TCells): Int64;
var
  Index, State, Value, Offset: Int64;
begin
  SetLength(Cells, Size);
  SetLength(Offsets, Size);
  State := Seed;
  Result := 0;
  for Index := 0 to Size - 1 do
  begin
    State := (State * 1664525 + 1013904223) mod 4294967296;
    Value := State * 65536 + Index;
    State := (State * 1664525 + 1013904223) mod 4294967296;
    Offset := (State div 65536) mod Size;
    Cells[Index] := Value;
    Offsets[Index] := Offset;
    Result := (Result * 257 + Value + Offset) mod 2147483647;
  end;
end;

function Run(Kernel: TKernel; Work, Size, Seed: Int64; const Cells, Offsets: TCells): Int64;
var
  Index, Pass, State: Int64;
begin
  State := Seed;
  Result := 0;
  case Kernel of
    Reduction:
      for Pass := 1 to Work do
      begin
        State := (State * 17 + 11) and 65535;
        Result := Result + State;
      end;
    Division:
      for Pass := 1 to Work do
      begin
        State := (State * 17 + 11) and 65535;
        Result := Result + State div Size - State mod Size;
      end;
    Sequential, Indirect:
      for Pass := 1 to Work do
        if Kernel = Sequential then
          for Index := 0 to Size - 1 do
            Result := Result + Cells[Index]
        else
          for Index := 0 to Size - 1 do
            Result := Result + Cells[Offsets[Index]];
  end;
  Result := Result + State;
end;

var
  Kernel: TKernel;
  Cells, Offsets: TCells;
  Work, Size, Seed, InputDigest, Warmup, Digest: Int64;
  StartedAt, Elapsed: QWord;
begin
  if ParamCount <> 4 then Halt(2);
  case ParamStr(1) of
    'loop-reduction': Kernel := Reduction;
    'i64-div-rem': Kernel := Division;
    'memory-read-sequential': Kernel := Sequential;
    'memory-read-random': Kernel := Indirect;
    else Halt(2);
  end;
  Work := StrToInt64(ParamStr(2));
  Size := StrToInt64(ParamStr(3));
  Seed := StrToInt64(ParamStr(4));
  if (Work < 1) or (Work > 200000000) or (Size < 1) or (Size > 65536)
      or (Seed < 0) or (Seed > 65535) then Halt(2);

  InputDigest := 0;
  Cells := nil;
  Offsets := nil;
  if Kernel in [Sequential, Indirect] then
    InputDigest := PrepareMemory(Size, Seed, Cells, Offsets);
  Warmup := Run(Kernel, Work div 20 + 1, Size, Seed, Cells, Offsets);
  StartedAt := GetTickCount64;
  Digest := Run(Kernel, Work, Size, Seed, Cells, Offsets);
  Elapsed := GetTickCount64 - StartedAt;
  WriteLn('elapsed_ns=', Elapsed * 1000000);
  WriteLn('input_digest=', InputDigest);
  WriteLn('digest=', Digest);
  WriteLn('warmup_digest=', Warmup);
end.
