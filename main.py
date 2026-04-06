import os
import time
import requests
from fastapi import FastAPI, BackgroundTasks, Header, HTTPException
from fastapi.responses import HTMLResponse
from google import genai
from google.genai import types

app = FastAPI()
jobs = {}


# ---------------- 后端任务 ----------------

def process_podcast(job_id: str, audio_url: str, user_api_key: str):
    jobs[job_id] = "DOWNLOADING"
    local_filename = f"temp_{job_id}.mp3"

    try:
        # 1. 下载音频
        with requests.get(audio_url, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(local_filename, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)

        client = genai.Client(api_key=user_api_key)

        # 2. 上传到 Google Files API
        jobs[job_id] = "UPLOADING TO GOOGLE"
        audio_file = client.files.upload(file=local_filename)

        jobs[job_id] = "PROCESSING ON GOOGLE"
        while audio_file.state.name == "PROCESSING":
            time.sleep(2)
            audio_file = client.files.get(name=audio_file.name)

        if audio_file.state.name != "ACTIVE":
            raise Exception("Google 处理音频失败！")

        jobs[job_id] = "AI TRANSCRIBING & SUMMARIZING"

        # 3. 🤖 强制约束：在后台默默计算秒数，但绝不在网页上显示数字！
        prompt = """
        你是一个顶级的音频分析专家。请仔细听这段音频，严格完成以下两个任务：

        任务 1 (核心)：输出完整且精心编写的全文逐字稿 (Transcript)。
        请把对话切分成合理的短句。每句话**必须**带有它在音频中精准的起始秒数(start_seconds)。千万不能瞎编，必须和音频发音同步！

        任务 2 (Bonus)：将音频划分为几个核心大段落，并提炼出核心观点 (Main Points)。
        给出每个大段落的起始秒数，并用中文写出该段落的深度归纳总结。
        """

        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=[audio_file, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema={
                    "type": "OBJECT",
                    "properties": {
                        # 核心功能：后台记录秒数
                        "full_transcript": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "start_seconds": {"type": "INTEGER"},  # 默默记录，用于点击
                                    "text": {"type": "STRING"}
                                },
                                "required": ["start_seconds", "text"]
                            }
                        },
                        # Bonus：观点卡片也记录秒数
                        "key_points_bonus": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "start_seconds": {"type": "INTEGER"},
                                    "title": {"type": "STRING"},
                                    "summary_zh": {"type": "STRING"}
                                },
                                "required": ["start_seconds", "title", "summary_zh"]
                            }
                        }
                    },
                    "required": ["full_transcript", "key_points_bonus"]
                }
            ),
        )

        jobs[job_id] = "DONE"
        jobs[f"{job_id}_result"] = response.text

    except Exception as e:
        jobs[job_id] = f"FAILED: {str(e)}"
    finally:
        # 资产清理
        if os.path.exists(local_filename):
            os.remove(local_filename)


@app.post("/api/analyze")
async def analyze_podcast(audio_url: str, background_tasks: BackgroundTasks, x_gemini_key: str = Header(None)):
    if not x_gemini_key:
        raise HTTPException(status_code=400, detail="请先填写 API Key")
    job_id = "job_" + str(int(time.time()))
    jobs[job_id] = "QUEUED"
    background_tasks.add_task(process_podcast, job_id, audio_url, x_gemini_key)
    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
async def get_status(job_id: str):
    return {"status": jobs.get(job_id, "NOT_FOUND"), "result": jobs.get(f"{job_id}_result", None)}


# ---------------- 前端页面 ----------------

@app.get("/", response_class=HTMLResponse)
async def home():
    return """
    <!DOCTYPE html>
    <html lang="zh">
    <head>
        <meta charset="UTF-8">
        <title>播客智能转录与观点提取</title>
        <script src="https://cdn.tailwindcss.com"></script>
    </head>
    <body class="bg-slate-50 p-8">
        <div class="max-w-6xl mx-auto bg-white p-6 rounded-lg shadow-md">

            <div class="mb-6 p-4 bg-yellow-50 border border-yellow-200 rounded">
                <label class="block text-sm font-medium text-gray-700 mb-1">🔐 你的 Gemini API Key</label>
                <input id="apiKeyInput" type="password" placeholder="AIzaSy..." class="border p-2 w-full rounded">
            </div>

            <h1 class="text-2xl font-bold mb-4">🎙️ 播客智能转录与观点提取工具</h1>

            <div class="flex gap-2 mb-6">
                <input id="urlInput" type="text" placeholder="粘贴你的播客 .mp3 链接..." class="border p-2 flex-grow rounded">
                <button onclick="startAnalysis()" class="bg-indigo-600 text-white px-4 py-2 rounded hover:bg-indigo-700">分析播客</button>
            </div>

            <div id="statusDiv" class="text-sm text-gray-500 mb-4 hidden">
                当前状态: <span id="statusText" class="font-bold text-indigo-600">排队中...</span>
            </div>

            <audio id="player" controls class="w-full mb-6 hidden"></audio>

            <div id="resultArea" class="hidden grid grid-cols-3 gap-6">

                <div class="col-span-2 border p-6 rounded h-[600px] overflow-y-auto bg-slate-50">
                    <h2 class="font-bold text-lg mb-4 text-slate-700">📜 全文逐字稿 (点击文字跳转对应音频)</h2>
                    <div id="transcriptList" class="space-y-4 text-gray-800 leading-relaxed text-sm"></div>
                </div>

                <div class="col-span-1 border p-4 rounded h-[600px] overflow-y-auto bg-white">
                    <h2 class="font-bold text-lg mb-4 text-slate-700">💡 核心观点归纳</h2>
                    <div id="segmentList" class="space-y-4"></div>
                </div>

            </div>
        </div>

        <script>
            let intervalId;

            async function startAnalysis() {
                const url = document.getElementById('urlInput').value;
                const apiKey = document.getElementById('apiKeyInput').value;
                if (!apiKey) { alert('请先填写 API Key！'); return; }

                document.getElementById('statusDiv').classList.remove('hidden');

                const res = await fetch(`/api/analyze?audio_url=${encodeURIComponent(url)}`, { 
                    method: 'POST', headers: { 'X-Gemini-Key': apiKey }
                });
                const data = await res.json();
                intervalId = setInterval(() => checkStatus(data.job_id), 3000);
            }

            async function checkStatus(jobId) {
                const res = await fetch(`/api/status/${jobId}`);
                const data = await res.json();
                document.getElementById('statusText').innerText = data.status;

                if (data.status.startsWith('FAILED')) {
                    clearInterval(intervalId);
                    alert('任务失败：' + data.status);
                }

                if (data.status === 'DONE' && data.result) {
                    clearInterval(intervalId);
                    renderResult(data.result, document.getElementById('urlInput').value);
                }
            }

            function renderResult(jsonStr, audioUrl) {
                const data = JSON.parse(jsonStr);
                document.getElementById('resultArea').classList.remove('hidden');

                const player = document.getElementById('player');
                player.classList.remove('hidden');
                player.src = audioUrl;

                // 1. 渲染左栏：纯文本 Transcript（隐藏时间戳，但保留点击跳转）
                const transList = document.getElementById('transcriptList');
                transList.innerHTML = '';

                data.full_transcript.forEach(seg => {
                    const span = document.createElement('span');
                    // 💡 加了 hover 效果和手型指针，点击文字触发跳转
                    span.className = "inline-block mb-2 mr-2 p-1 hover:bg-indigo-50 hover:text-indigo-600 cursor-pointer rounded transition";
                    span.innerText = seg.text;

                    span.onclick = () => {
                        player.currentTime = seg.start_seconds;
                        player.play();
                    };

                    transList.appendChild(span);
                });

                // 2. 渲染右栏：观点卡片（同样保留点击跳转）
                const segList = document.getElementById('segmentList');
                segList.innerHTML = '';
                data.key_points_bonus.forEach(seg => {
                    const div = document.createElement('div');
                    div.className = "p-3 border border-slate-200 rounded-lg bg-slate-50 hover:bg-indigo-50 cursor-pointer transition";
                    div.innerHTML = `
                        <div class="flex justify-between items-center mb-1">
                            <span class="font-bold text-indigo-600 text-sm">📍 ${seg.title}</span>
                        </div>
                        <p class="text-gray-600 text-xs leading-relaxed">${seg.summary_zh}</p>
                    `;

                    div.onclick = () => {
                        player.currentTime = seg.start_seconds;
                        player.play();
                    };

                    segList.appendChild(div);
                });
            }
        </script>
    </body>
    </html>
    """