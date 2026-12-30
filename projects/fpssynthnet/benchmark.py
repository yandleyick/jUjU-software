"""Compare matched PyTorch and TensorRT inference on an idle GPU. Built engines stay in memory."""
import argparse
import time
from pathlib import Path
import subprocess
import statistics

import numpy as np
import torch
import tensorrt as trt

from download import fetch
from model import load_model


def build():
    logger = trt.Logger(trt.Logger.WARNING)
    builder = trt.Builder(logger)
    flag = 1 << int(trt.NetworkDefinitionCreationFlag.STRONGLY_TYPED)
    net = builder.create_network(flag)
    parser = trt.OnnxParser(net, logger)
    if not parser.parse(fetch("onnx").read_bytes()):
        raise RuntimeError([str(parser.get_error(i)) for i in range(parser.num_errors)])
    cfg = builder.create_builder_config()
    net.get_input(0).shape = (1,15,1088,1920)
    cfg.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 8192 * 1024**2)
    cfg.builder_optimization_level = 3
    start = time.perf_counter()
    plan = builder.build_serialized_network(net, cfg)
    if plan is None:
        raise RuntimeError("Engine build failed")
    print("Build seconds", round(time.perf_counter() - start, 1), flush=True)
    rt = trt.Runtime(logger)
    engine = rt.deserialize_cuda_engine(plan)
    ctx = engine.create_execution_context()
    inp = torch.empty((1,15,1088,1920), device="cuda")
    out = torch.empty((1,3,2176,3840), device="cuda")
    for k, v in (("input",inp), ("output",out)):
        if (engine.get_tensor_dtype(k) != trt.float32 or tuple(ctx.get_tensor_shape(k)) != tuple(v.shape)
                or not ctx.set_tensor_address(k, v.data_ptr())):
            raise RuntimeError(k)
    def run():
        if not ctx.execute_async_v3(torch.cuda.current_stream().cuda_stream):
            raise RuntimeError("TensorRT inference failed")
        return out
    return inp, run, (logger,rt,engine,ctx)


def capture(fn):
    for _ in range(3):
        fn()
    torch.cuda.synchronize()
    graph = torch.cuda.CUDAGraph()
    with torch.cuda.graph(graph, stream=torch.cuda.current_stream()):
        output = fn()
    def play():
        graph.replay()
        return output
    return play


def timed(fn, repeat):
    starts, ends = [], []
    for _ in range(repeat):
        a,b = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        a.record()
        fn()
        b.record()
        starts.append(a)
        ends.append(b)
    torch.cuda.synchronize()
    return [a.elapsed_time(b) for a,b in zip(starts,ends)]


def compare(src):
    cmd = ["ffmpeg","-v","error","-nostdin","-i",str(src),"-map","0:v:0","-frames:v","7",
           "-vf","scale=1920:1080:in_color_matrix=bt709:out_range=full,format=rgb24","-f","rawvideo","pipe:1"]
    frames = np.frombuffer(subprocess.check_output(cmd), np.uint8).reshape(7,1080,1920,3).copy()
    data = torch.from_numpy(frames).cuda().permute(0,3,1,2).float()/255
    data = torch.nn.functional.pad(data,(0,0,4,4),mode="reflect")
    model = load_model(fetch("torch")).half().to(device="cuda",memory_format=torch.channels_last)
    print(torch.cuda.get_device_name(),torch.__version__,trt.__version__,flush=True)
    x, trun, keep = build()
    p = torch.empty_like(x, dtype=torch.float16, memory_format=torch.channels_last)
    def feed(i):
        x.copy_(data[i:i+5].reshape_as(x))
        p.copy_(x)
    feed(0)
    pt = capture(lambda: model(p,return_aux=False).float())
    fast = capture(trun)
    times = {"torch":[], "trt":[]}
    for i in range(3):
        feed(i)
        y = pt()[:,:,8:-8,:]
        z = fast()[:,:,8:-8,:]
        if not (y.isfinite().all() and z.isfinite().all()):
            raise RuntimeError("Nonfinite output")
        delta = (y-z).abs()*255
        print("Window",i,"mean / max absolute difference (0-255)",float(delta.mean()),float(delta.max()))
        for which in (["torch","trt"] if i%2==0 else ["trt","torch"]):
            times[which].extend(timed(pt if which=="torch" else fast,10))
    for name, vals in times.items():
        print(name, "median ms/frame",round(statistics.median(vals),2),
              "mean inference fps",round(1000/statistics.mean(vals),3))
    print("Model timing only. Check the complete decode, inference and encode path separately.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("clip",type=Path,help="SDR 16:9 sample, seven or more frames")
    with torch.inference_mode(), torch.cuda.stream(torch.cuda.Stream()):
        compare(p.parse_args().clip)

