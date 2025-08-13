#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Adobe Premiere Pro Automation - FINAL VERSION
============================================
Автоматизация создания проекта в Adobe Premiere Pro через BridgeTalk
Перестроено под логику vmixreelsbase
"""

import os
import sys
import json
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from typing import List, Tuple, Optional
import subprocess
from datetime import datetime

# ---------- ISU helpers ----------

_jump_re = re.compile(r"^\d[A-Za-z]")

def is_spin(name: str) -> bool:
    return "Sp" in name

def is_sequence(name: str) -> bool:
    return "Sq" in name

def is_jump(name: str) -> bool:
    if "+" in name:
        return True
    return bool(_jump_re.match(name))

def combo_len(name: str) -> int:
    if "+" not in name:
        return 1
    return name.count("+") + 1

def element_duration_seconds(name: str) -> float:
    """Определяет длительность элемента на основе его имени."""
    if is_spin(name): 
        return 10.0  # Вращения
    if is_sequence(name): 
        return 7.0  # Дороги и последовательности
    if is_jump(name): 
        if "+" in name:  # Каскады прыжков
            return 5.0 + 3.0 * (combo_len(name) - 1)
        return 5.0  # Одиночные прыжки
    return 7.0  # По умолчанию

def load_isu_elements(json_path: str, time_offset: float = 0.0) -> List[Tuple[float, float, str]]:
    """Загружает элементы из JSON файла ISU"""
    with open(json_path, "r", encoding="utf-8") as f:
        root = json.load(f)
    obj = root.get("data", root)
    elems = obj.get("elements", obj if isinstance(obj, list) else [])
    out = []
    for it in elems:
        if not isinstance(it, dict):
            continue
        start_ms = it.get("startTime")
        label = (it.get("element") or "").strip()
        if start_ms is None or start_ms < 0 or not label:
            continue
        s = float(start_ms) / 1000.0 + time_offset
        dur = element_duration_seconds(label)
        e = s + dur
        out.append((s, e, label))
    out.sort(key=lambda x: x[0])
    return out

# ---------- ExtendScript Generator ----------

JSX_TEMPLATE = r'''/* Auto Highlight Builder — правильная логика
   Создает секвенцию с нарезками элементов и slow-mo
   Титры на верхних дорожках для оверлея
*/
(function () {
    // лог на рабочий стол
    var LOG=(function(){
    var logFile=null;
    function init(projectPath){
        try{
            logFile=new File(projectPath + "/auto_highlight_log.txt");
            if(!logFile.exists){logFile.open("w"); logFile.write("==== Лог автосборки хайлайтов ===="); logFile.close();}
        }catch(e){ try{$.writeln("LOG init error: "+e);}catch(_){} }
    }
    function w(s){
        try{
            if(!logFile){return;}
            logFile.open("a");
            logFile.write("[" + new Date().toISOString().replace("T"," ").split(".")[0] + "] " + s + "\n");
            logFile.close();
        }catch(e){ try{$.writeln("LOG write error: "+e);}catch(_){} }
    }
    return {init:init, w:w};
})();

    // Функция для определения длительности элемента
    function element_duration_seconds(name) {
        if (name.indexOf("Sp") > -1) return 10.0; // Вращения
        if (name.indexOf("Sq") > -1) return 7.0;  // Дороги и последовательности
        if (/^\d[A-Za-z]/.test(name)) {          // Прыжки
            if (name.indexOf("+") > -1) {        // Каскады прыжков
                var jumps = name.split("+").length;
                return 5.0 + 3.0 * (jumps - 1);
            }
            return 5.0; // Одиночные прыжки
        }
        return 7.0; // По умолчанию
    }

    function readTextFile(path){
        var f=new File(path);
        LOG.w("trying to read: " + path);
        LOG.w("file exists: " + f.exists);
        if(!f.exists){alert("Job JSON не найден: "+path); LOG.w("no job json"); return null;}
        if(f.open("r")){var s=f.read(); f.close(); LOG.w("read success, length: " + s.length); return s;}
        alert("Не удалось открыть: "+path); LOG.w("open fail"); return null;
    }

    function ensureBin(name){
        var root=app.project.rootItem;
        for(var i=0;i<root.children.numItems;i++){
            var it=root.children[i];
            if(it && it.type===ProjectItemType.BIN && it.name===name) return it;
        }
        return root.createBin(name);
    }

    // нормализация и матчинг
    function basename(p){ if(!p) return ""; var s=(""+p).replace(/\\/g,"/"); var i=s.lastIndexOf("/"); return (i>=0)?s.substring(i+1):s; }
    function norm(p){ return (""+p).replace(/\\/g,"/").toLowerCase(); }
    function stem(p){ var b=basename(p); var d=b.lastIndexOf("."); return (d>0)?b.substring(0,d):b; }
    function scanClips(bin){
        var arr=[];
        (function walk(b){
            for(var i=0;i<b.children.numItems;i++){
                var it=b.children[i]; if(!it) continue;
                if(it.type===ProjectItemType.BIN){ walk(it); continue; }
                if(it.type===ProjectItemType.CLIP){
                    var mp=""; try{ mp=it.getMediaPath()||""; }catch(e){}
                    arr.push({it:it, path:mp, base:basename(mp), name:it.name, stem:stem(it.name)});
                }
            }
        })(bin);
        return arr;
    }
    function matchInOrder(paths, bin){
        var pool=scanClips(bin), used={}, out=[];
        function keyEq(a,b){ return a.toLowerCase()===b.toLowerCase(); }
        for(var p=0;p<paths.length;p++){
            var wantP=norm(paths[p]), wantB=basename(paths[p]), wantS=stem(paths[p]).toLowerCase();
            var idx=-1;
            // 1) по полному пути
            for(var i=0;i<pool.length && idx<0;i++){
                if(used[i]) continue;
                var mp=pool[i].path?norm(pool[i].path):"";
                if(mp && mp===wantP) idx=i;
            }
            // 2) по basename
            for(var i=0;i<pool.length && idx<0;i++){
                if(used[i]) continue;
                if(keyEq(pool[i].base, wantB) || keyEq(pool[i].name, wantB)) idx=i;
            }
            // 3) по stem (имя без расширения)
            for(var i=0;i<pool.length && idx<0;i++){
                if(used[i]) continue;
                if(pool[i].stem && pool[i].stem.toLowerCase()===wantS) idx=i;
            }
            if(idx>=0){ used[idx]=1; out.push(pool[idx].it); LOG.w("match: "+(p+1)+") "+basename(paths[p])+" -> "+pool[idx].it.name); }
            else      { LOG.w("match: "+(p+1)+") "+basename(paths[p])+" -> NOT FOUND"); }
        }
        LOG.w("matched: "+out.length+" / "+paths.length);
        return out;
    }

    function importAllAndWait(paths, targetBin){
        var ok=false;
        try{ ok=app.project.importFiles(paths, 1, targetBin||app.project.rootItem, 0); }catch(e){ LOG.w("import threw: "+e); }
        LOG.w("batch import -> "+ok+" (count="+paths.length+")");
        // просто подождём немного, чтобы Project Panel обновился
        var t=0; while(t<8000){ $.sleep(200); t+=200; }
        return matchInOrder(paths, targetBin);
    }

    function setupLogger(projectPath) {
        var logFilePath = projectPath + "/auto_highlight_log.txt";
        var LOG = (function () {
            function writeLog(message) {
                try {
                    var f = new File(logFilePath);
                    if (!f.exists) {
                        f.open("w", "TEXT", "UTF-8");
                        f.write("==== Лог автосборки хайлайтов ====\n");
                    } else {
                        f.open("a", "TEXT", "UTF-8");
                    }
                    var timestamp = new Date().toISOString().replace("T", " ").split(".")[0];
                    f.write("[" + timestamp + "] " + message + "\n");
                    f.close();
                } catch (e) {
                    $.writeln("Ошибка записи лога: " + e);
                }
            }
            return { w: writeLog };
        })();
        return LOG;
    }

    function main(){
        var jobPath="{{JOB_JSON_PATH}}";
        var projectPath = new File(jobPath).parent.fsName.replace(/\\/g, "/");
        LOG.init(projectPath);
        LOG.w("==== START " + new Date() + " ====");
        LOG.w("JOB: " + jobPath);
        LOG.w("Текущая директория: " + Folder.current.fsName);

        if(typeof app==="undefined"){ alert("Запускайте из Premiere."); return; }

        var raw=readTextFile(jobPath); if(!raw) return;
        var job=JSON.parse(raw);

        var seqName = job.sequence_name || ("AutoHighlight_"+(new Date().getTime()));
        var binName = job.bin_name || "AutoHighlight";
        var bin = ensureBin(binName);

        // Импортируем все файлы
        var items = importAllAndWait(job.clips, bin);
        if(!items.length){ alert("Не удалось сопоставить клипы."); LOG.w("no items"); return; }

        // Находим основные файлы
        var videoClip = null;
        var musicClip = null;
        var nameTitleClip = null;
        var resultTitleClip = null;

        for(var i=0; i<items.length; i++){
            var item = items[i];
            var path = item.getMediaPath ? item.getMediaPath() : "";
            var name = item.name.toLowerCase();
            var ext = path.toLowerCase();
            
            LOG.w("Checking item " + (i+1) + ": " + item.name + " (path: " + path + ")");
            
            // Сначала проверяем титры по имени
            if(name.indexOf("name") > -1 || name.indexOf("имя") > -1){
                nameTitleClip = item;
                LOG.w("Found name title: " + item.name);
            } else if(name.indexOf("result") > -1 || name.indexOf("результат") > -1){
                resultTitleClip = item;
                LOG.w("Found result title: " + item.name);
            } 
            // Затем проверяем по расширению
            else if(ext.indexOf(".mp3") > -1 || ext.indexOf(".wav") > -1 || ext.indexOf(".m4a") > -1){
                musicClip = item;
                LOG.w("Found music: " + item.name);
            } else if(ext.indexOf(".mp4") > -1 || ext.indexOf(".mov") > -1 || ext.indexOf(".mxf") > -1){
                // Если это не титр, то это основное видео
                if(!videoClip) {
                    videoClip = item;
                    LOG.w("Found main video: " + item.name);
                }
            }
        }

        if(!videoClip){ 
            LOG.w("ERROR: Video file not found!");
            LOG.w("Available items:");
            for(var i=0; i<items.length; i++){
                LOG.w("  " + (i+1) + ") " + items[i].name + " (type: " + items[i].type + ")");
            }
            alert("Видео файл не найден! Проверьте лог на рабочем столе.");
            return; 
        }
        
        LOG.w("Video clip found: " + videoClip.name);
        var mainVideoDuration = 0;
        try {
            // Попытка получить длительность через duration
            if (videoClip.duration && videoClip.duration.seconds) {
                mainVideoDuration = videoClip.duration.seconds;
            } else {
                // Альтернативный способ через точки входа и выхода
                var inPoint = videoClip.getInPoint();
                var outPoint = videoClip.getOutPoint();
                mainVideoDuration = (outPoint - inPoint) / videoClip.getFootageInterpretation().frameRate;
            }
            LOG.w("Video duration: " + mainVideoDuration.toFixed(2) + " seconds");
        } catch(e) {
            LOG.w("Could not get video duration: " + e);
            mainVideoDuration = 240.0; // Используем значение по умолчанию
        }

        // Создаем последовательность
        var sequence = app.project.createNewSequence(seqName, "1080p 50fps", "1080p 50fps");
        var videoTracks = sequence.videoTracks;
        var audioTracks = sequence.audioTracks;

        // Создаем дополнительные дорожки если нужно
        while(videoTracks.length < 3) sequence.insertVideoTrack();
        while(audioTracks.length < 2) sequence.insertAudioTrack();

        var mainVideoTrack = videoTracks[0];  // Основное видео
        var subVideoTrack  = videoTracks[1];  // Сабклипы
        var titleVideoTrack = videoTracks[2]; // Титры
        var musicAudioTrack = audioTracks[1]; // Музыка (A2)

        // Добавляем основное видео (полное)
        mainVideoTrack.insertClip(videoClip, 0);
        LOG.w("Added main video: " + mainVideoDuration.toFixed(2) + "s");

        
        // === Сабклипы сразу после основного видео, без slow-mo ===
        var currentTime = mainVideoDuration;
        var sumElementsDuration = 0.0;

        if (job.elements && job.elements.length > 0) {
            LOG.w("Adding " + job.elements.length + " elements as subclips");
            for (var i = 0; i < job.elements.length; i++) {
                var elem = job.elements[i];
                var start = elem[0];
                var label = elem[2];
                var duration = element_duration_seconds(label);
                if (start < 0 || duration <= 0) {
                    LOG.w("Skip bad element #" + (i+1) + " " + label + " start=" + start + " dur=" + duration);
                    continue;
                }
                var endTime = start + duration;
                try {
                    var subPi = videoClip.createSubClip("SubClip_" + label, start, endTime, true, true);
                    if (!subPi) { LOG.w("Failed to create subclip: " + label); continue; }
                    var ti = subVideoTrack.insertClip(subPi, currentTime);
                    LOG.w("Added element " + (i+1) + ": " + label + " at " + currentTime.toFixed(2) + "s; dur=" + duration.toFixed(2) + "s");
                    currentTime += duration;
                    sumElementsDuration += duration;
                } catch (e) {
                    LOG.w("Error creating/inserting subclip '" + label + "': " + e);
                }
            }
        }

        // === Музыка: A2, поверх блока сабклипов, лупим и обрезаем по концу блока ===
        var elementsStart = mainVideoDuration;
        var elementsEnd   = mainVideoDuration + sumElementsDuration;
        if (musicClip && sumElementsDuration > 0) {
            var musicStart = elementsStart;
            var musicPos   = musicStart;
            var musicDur   = 0;
            try { musicDur = (musicClip.duration && musicClip.duration.seconds) ? musicClip.duration.seconds : 0; } catch(e){ musicDur = 0; }
            if (musicDur <= 0) {
                LOG.w("Music clip duration unknown or zero; inserting once at " + musicStart.toFixed(2));
                musicAudioTrack.insertClip(musicClip, musicStart);
            } else {
                while (musicPos < elementsEnd - 0.001) {
                    var remain = elementsEnd - musicPos;
                    if (remain >= musicDur - 0.001) {
                        musicAudioTrack.insertClip(musicClip, musicPos);
                        LOG.w("Loop music full at " + musicPos.toFixed(2));
                        musicPos += musicDur;
                    } else {
                        try {
                            var tailPi = musicClip.createSubClip("MusicTail", 0, remain, true, true);
                            musicAudioTrack.insertClip(tailPi, musicPos);
                            LOG.w("Loop music tail " + remain.toFixed(2) + "s at " + musicPos.toFixed(2));
                            musicPos += remain;
                        } catch (e) {
                            LOG.w("Failed to create music tail: " + e + " — fallback insert full");
                            musicAudioTrack.insertClip(musicClip, musicPos);
                            musicPos = elementsEnd;
                        }
                    }
                }
            }
        }

        // Добавляем титр имени // (накладывается на основное видео)
 // // (накладывается на основное видео)
        if (nameTitleClip) {
            var nameTime = job.settings ? job.settings.name_time : 10.0;
            var nameDur = 5.0; try { if (nameTitleClip.duration && nameTitleClip.duration.seconds) { nameDur = nameTitleClip.duration.seconds; } } catch(e){}
            if (nameDur > 8.0) nameDur = 8.0;
            try {
                var namePi = nameTitleClip;
                try { var realDur = (nameTitleClip.duration && nameTitleClip.duration.seconds) ? nameTitleClip.duration.seconds : nameDur; if (realDur > nameDur + 0.001) { namePi = nameTitleClip.createSubClip("NameTitleShort", 0, nameDur, true, true); } } catch(_){ }
                titleVideoTrack.insertClip(namePi, nameTime);
                LOG.w("Added name title at " + nameTime + "s (dur<=8s)");
            } catch(e) { LOG.w("Failed to insert name title: " + e); }
        }

        // Добавляем титр результатов (за result_before_end секунд до конца всего видео)
        if (resultTitleClip) {
            var resultBeforeEnd = job.settings ? job.settings.result_before_end : 10.0;
            var sumElementsDuration = (typeof sumElementsDuration !== "undefined") ? sumElementsDuration : 0;
            var paddedTotal = mainVideoDuration + Math.max(40.0, sumElementsDuration);
            var resultDur = 5.0; try{ if (resultTitleClip.duration && resultTitleClip.duration.seconds){ resultDur = resultTitleClip.duration.seconds; } }catch(e){}
            if (resultDur > 8.0) resultDur = 8.0;
            var resultTime = paddedTotal - resultBeforeEnd - resultDur; if (resultTime < 0) resultTime = 0;
            try {
                var resPi = resultTitleClip;
                try { var realDur = (resultTitleClip.duration && resultTitleClip.duration.seconds) ? resultTitleClip.duration.seconds : resultDur; if (realDur > resultDur + 0.001) { resPi = resultTitleClip.createSubClip("ResultTitleShort", 0, resultDur, true, true); } } catch(_){ }
                titleVideoTrack.insertClip(resPi, resultTime);
                LOG.w("Added result title at " + resultTime.toFixed(2) + "s (padded total: " + paddedTotal.toFixed(2) + "s)");
            } catch(e) {
                LOG.w("Failed to insert result title: " + e);
            }
        }
app.project.activeSequence = sequence;
        try {
            var sequenceEndSeconds = sequence.end && sequence.end.seconds ? sequence.end.seconds : currentTime;
            LOG.w("Секвенция создана: " + seqName + " (длительность: " + sequenceEndSeconds.toFixed(2) + " сек)");
        } catch(e) {
            LOG.w("Не удалось получить длительность секвенции: " + e);
            LOG.w("Секвенция создана: " + seqName + " (длительность неизвестна)");
        }
        LOG.w("Готово (автосборка хайлайтов)");
        
        alert(
            "Автоматический хайлайт создан успешно!\n\n" +
            "Секвенция: " + seqName + "\n" +
            "Длительность: " + sequenceEndSeconds.toFixed(2) + " секунд\n" +
            "Элементов: " + (job.elements ? job.elements.length : 0) + "\n\n" +
            "Готов к рендеру!"
        );
    }
    main();
})();
'''

def generate_extendscript(
    video_path: str,
    elements: List[Tuple[float, float, str]],
    music_path: Optional[str],
    name_clip_path: Optional[str],
    result_clip_path: Optional[str],
    name_time: float,
    result_before_end: float,
    slowmo_speed: float,
    prepad: float,
    postpad: float,
    output_project_path: str
) -> str:
    """Генерирует ExtendScript для Adobe Premiere Pro"""
    
    # Создаем список клипов для импорта
    clips_to_import = []
    
    # Основное видео (обрезаем 1с в начале и 3с в конце)
    main_start = 1.0 + prepad
    main_end = 60.0 - 3.0 - postpad  # Предполагаем 60 секунд, можно будет уточнить
    clips_to_import.append({
        "path": video_path,
        "start": main_start,
        "end": main_end,
        "type": "main"
    })
    
    # Slow-mo элементы
    for i, (start, end, label) in enumerate(elements):
        clips_to_import.append({
            "path": video_path,
            "start": start + prepad,
            "end": end + postpad,
            "type": "slowmo",
            "label": label,
            "speed": slowmo_speed
        })
    
    # Музыка
    if music_path:
        clips_to_import.append({
            "path": music_path,
            "type": "music"
        })
    
    # Титры
    if name_clip_path:
        clips_to_import.append({
            "path": name_clip_path,
            "type": "title_name",
            "time": name_time
        })
    
    if result_clip_path:
        clips_to_import.append({
            "path": result_clip_path,
            "type": "title_result",
            "time": result_before_end
        })
    
    # Создаем job JSON с правильной структурой
    clips_list = [video_path]  # Основное видео
    if music_path:
        clips_list.append(music_path)
    if name_clip_path:
        clips_list.append(name_clip_path)
    if result_clip_path:
        clips_list.append(result_clip_path)
    
    job = {
        "sequence_name": f"AutoHighlight_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        "bin_name": "AutoHighlight",
        "clips": clips_list,
        "elements": elements,
        "settings": {
            "slowmo_speed": slowmo_speed,
            "prepad": prepad,
            "postpad": postpad,
            "name_time": name_time,
            "result_before_end": result_before_end
        }
    }
    
    # Сохраняем job JSON
    job_path = "auto_highlight_job.json"
    with open(job_path, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False, indent=2)
    
    # Генерируем JSX с абсолютным путем к JSON
    job_absolute_path = os.path.abspath(job_path).replace("\\", "/")
    jsx_code = JSX_TEMPLATE.replace("{{JOB_JSON_PATH}}", job_absolute_path)
    
    return jsx_code

# ---------- GUI Application ----------

class PremiereAutomationGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Adobe Premiere Pro Automation")
        self.root.geometry("900x700")
        self.setup_ui()
        
    def setup_ui(self):
        # Основные файлы
        main_frame = ttk.LabelFrame(self.root, text="Основные файлы")
        main_frame.pack(fill="x", padx=10, pady=5)
        
        # Видео
        ttk.Label(main_frame, text="Исходное видео:").grid(row=0, column=0, sticky="w", padx=5, pady=2)
        self.video_path = tk.StringVar()
        ttk.Entry(main_frame, textvariable=self.video_path, width=60).grid(row=0, column=1, padx=5, pady=2)
        ttk.Button(main_frame, text="Выбрать", command=self.pick_video).grid(row=0, column=2, padx=5, pady=2)
        
        # JSON
        ttk.Label(main_frame, text="JSON файл:").grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self.json_path = tk.StringVar()
        ttk.Entry(main_frame, textvariable=self.json_path, width=60).grid(row=1, column=1, padx=5, pady=2)
        ttk.Button(main_frame, text="Выбрать", command=self.pick_json).grid(row=1, column=2, padx=5, pady=2)
        
        # Музыка
        ttk.Label(main_frame, text="Музыка (опц.):").grid(row=2, column=0, sticky="w", padx=5, pady=2)
        self.music_path = tk.StringVar()
        ttk.Entry(main_frame, textvariable=self.music_path, width=60).grid(row=2, column=1, padx=5, pady=2)
        ttk.Button(main_frame, text="Выбрать", command=self.pick_music).grid(row=2, column=2, padx=5, pady=2)
        
        # Титры
        ttk.Label(main_frame, text="Титр имени (MOV):").grid(row=3, column=0, sticky="w", padx=5, pady=2)
        self.name_clip_path = tk.StringVar()
        ttk.Entry(main_frame, textvariable=self.name_clip_path, width=60).grid(row=3, column=1, padx=5, pady=2)
        ttk.Button(main_frame, text="Выбрать", command=self.pick_name_clip).grid(row=3, column=2, padx=5, pady=2)
        
        ttk.Label(main_frame, text="Титр результатов (MOV):").grid(row=4, column=0, sticky="w", padx=5, pady=2)
        self.result_clip_path = tk.StringVar()
        ttk.Entry(main_frame, textvariable=self.result_clip_path, width=60).grid(row=4, column=1, padx=5, pady=2)
        ttk.Button(main_frame, text="Выбрать", command=self.pick_result_clip).grid(row=4, column=2, padx=5, pady=2)
        
        # Параметры
        params_frame = ttk.LabelFrame(self.root, text="Параметры")
        params_frame.pack(fill="x", padx=10, pady=5)
        
        # Slow-mo
        ttk.Label(params_frame, text="Скорость slow-mo:").grid(row=0, column=0, sticky="w", padx=5, pady=2)
        self.slowmo_speed = tk.DoubleVar(value=0.8)
        ttk.Entry(params_frame, textvariable=self.slowmo_speed, width=10).grid(row=0, column=1, padx=5, pady=2)
        
        # Pre/Post pad
        ttk.Label(params_frame, text="Prepad (с):").grid(row=0, column=2, sticky="w", padx=5, pady=2)
        self.prepad = tk.DoubleVar(value=0.0)
        ttk.Entry(params_frame, textvariable=self.prepad, width=10).grid(row=0, column=3, padx=5, pady=2)
        
        ttk.Label(params_frame, text="Postpad (с):").grid(row=0, column=4, sticky="w", padx=5, pady=2)
        self.postpad = tk.DoubleVar(value=0.0)
        ttk.Entry(params_frame, textvariable=self.postpad, width=10).grid(row=0, column=5, padx=5, pady=2)
        
        # Время титров
        ttk.Label(params_frame, text="Время титра имени (с):").grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self.name_time = tk.DoubleVar(value=10.0)
        ttk.Entry(params_frame, textvariable=self.name_time, width=10).grid(row=1, column=1, padx=5, pady=2)
        
        ttk.Label(params_frame, text="Титр результатов за (с) до конца:").grid(row=1, column=2, sticky="w", padx=5, pady=2)
        self.result_before_end = tk.DoubleVar(value=10.0)
        ttk.Entry(params_frame, textvariable=self.result_before_end, width=10).grid(row=1, column=3, padx=5, pady=2)
        
        # Кнопки
        button_frame = ttk.Frame(self.root)
        button_frame.pack(fill="x", padx=10, pady=10)
        
        ttk.Button(button_frame, text="Создать ExtendScript", command=self.create_script).pack(side="left", padx=5)
        ttk.Button(button_frame, text="Создать BridgeTalk скрипт", command=self.create_bridgetalk_script).pack(side="left", padx=5)
        ttk.Button(button_frame, text="Запустить BridgeTalk скрипт", command=self.run_bridgetalk_script).pack(side="left", padx=5)# Лог
        log_frame = ttk.LabelFrame(self.root, text="Лог")
        log_frame.pack(fill="both", expand=True, padx=10, pady=5)
        
        self.log_text = tk.Text(log_frame, height=15)
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
    def log(self, message):
        self.log_text.insert("end", f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n")
        self.log_text.see("end")
        self.root.update_idletasks()
        
    def log_success(self, message):
        self.log_text.insert("end", f"[{datetime.now().strftime('%H:%M:%S')}] ✅ {message}\n")
        self.log_text.see("end")
        self.root.update_idletasks()
        
    def pick_video(self):
        path = filedialog.askopenfilename(
            title="Выберите исходное видео",
            filetypes=[("Видео", "*.mp4 *.mov *.mxf *.mkv *.avi *.ts *.m4v"), ("Все файлы", "*.*")]
        )
        if path:
            self.video_path.set(path)
            
    def pick_json(self):
        path = filedialog.askopenfilename(
            title="Выберите JSON файл",
            filetypes=[("JSON", "*.json"), ("Все файлы", "*.*")]
        )
        if path:
            self.json_path.set(path)
            
    def pick_music(self):
        path = filedialog.askopenfilename(
            title="Выберите музыку",
            filetypes=[("Аудио", "*.mp3 *.wav *.m4a *.aac *.flac"), ("Все файлы", "*.*")]
        )
        if path:
            self.music_path.set(path)
            
    def pick_name_clip(self):
        path = filedialog.askopenfilename(
            title="Выберите титр имени (MOV)",
            filetypes=[("QuickTime MOV", "*.mov"), ("Все файлы", "*.*")]
        )
        if path:
            self.name_clip_path.set(path)
            
    def pick_result_clip(self):
        path = filedialog.askopenfilename(
            title="Выберите титр результатов (MOV)",
            filetypes=[("QuickTime MOV", "*.mov"), ("Все файлы", "*.*")]
        )
        if path:
            self.result_clip_path.set(path)
    
    def create_script(self):
        # Проверяем обязательные файлы
        if not self.video_path.get() or not os.path.exists(self.video_path.get()):
            messagebox.showerror("Ошибка", "Выберите корректное исходное видео")
            return
            
        if not self.json_path.get() or not os.path.exists(self.json_path.get()):
            messagebox.showerror("Ошибка", "Выберите корректный JSON файл")
            return
        
        try:
            # Загружаем элементы
            elements = load_isu_elements(self.json_path.get())
            self.log(f"Загружено {len(elements)} элементов из JSON");
            
            # Генерируем ExtendScript
            script = generate_extendscript(
                video_path=self.video_path.get(),
                elements=elements,
                music_path=self.music_path.get() if self.music_path.get() else None,
                name_clip_path=self.name_clip_path.get() if self.name_clip_path.get() else None,
                result_clip_path=self.result_clip_path.get() if self.result_clip_path.get() else None,
                name_time=self.name_time.get(),
                result_before_end=self.result_before_end.get(),
                slowmo_speed=self.slowmo_speed.get(),
                prepad=self.prepad.get(),
                postpad=self.postpad.get(),
                output_project_path="Auto_Highlight_Project.prproj"
            )
            
            # Сохраняем скрипт
            script_path = "auto_highlight_builder.jsx";
            with open(script_path, "w", encoding="utf-8") as f:
                f.write(script);
                
            self.log_success(f"ExtendScript сохранен: {script_path}");
            self.log_success(f"Job JSON сохранен: auto_highlight_job.json");
            self.log("🔄 ИСПРАВЛЕНИЯ В НОВОЙ ВЕРСИИ:");
            self.log("  • Правильные нарезки элементов (не копирование всего видео)");
            self.log("  • Титры на верхних дорожках для оверлея");
            self.log("  • Сабклипы без замедления, сразу после основного видео");
            self.log("  • Многодорожечная структура (V1: основное, V2: сабклипы, V3: титры, A2: музыка)");
            messagebox.showinfo("Успех", f"ExtendScript создан: {script_path}\n\n🔄 Исправлена логика нарезок и размещения титров!");
            
        except Exception as e:
            self.log(f"Ошибка: {e}");
            messagebox.showerror("Ошибка", str(e));
    
    def create_test_script(self):
        """Создает простой тестовый скрипт"""
        test_script = """// Тестовый скрипт для Adobe Premiere Pro
// Проверяем подключение к Premiere Pro

try {
    // Создаем тестовый проект
    var project = app.newProject();
    project.name = "Test Auto Highlight Project";
    
    // Создаем последовательность
    var sequence = project.createNewSequence("Test Sequence", "1080p 50fps", "1080p 50fps");
    
    alert("Тестовый проект создан успешно!\\n\\n" +
          "Теперь вы можете:\\n" +
          "1. Импортировать файлы\\n" +
          "2. Настроить параметры\\n" +
          "3. Запустить полную автоматизацию");
          
} catch (error) {
    alert("Ошибка при создании тестового проекта: " + error.message);
}
"""
        
        with open("test_script.jsx", "w", encoding="utf-8") as f:
            f.write(test_script);
            
        self.log("Тестовый скрипт создан: test_script.jsx");
        messagebox.showinfo("Тест", "Тестовый скрипт создан: test_script.jsx\n\nЗапустите его в ExtendScript Toolkit для проверки подключения.");
    
    def create_bridgetalk_script(self):
        """Создает BridgeTalk скрипт для автоматического запуска в Premiere Pro"""
        script_path = "auto_highlight_builder.jsx";
        if not os.path.exists(script_path):
            messagebox.showerror("Ошибка", "Сначала создайте ExtendScript");
            return;
        
        # Получаем абсолютный путь к JSX файлу
        jsx_absolute_path = os.path.abspath(script_path).replace("\\", "/");
        
        bridgetalk_script = f"""(function () {{
    var targets = ["premierepro-23.0","premierepro-24.0","premierepro"];
    var jsxFile = new File("{jsx_absolute_path}");
    if (!jsxFile.exists) {{ alert("JSX не найден: " + jsxFile.fsName); return; }}
    if (!jsxFile.open("r")) {{ alert("Не удалось открыть JSX"); return; }}
    var code = jsxFile.read(); jsxFile.close();
    var sent = false;
    for (var i=0; i<targets.length && !sent; i++){{
        try{{
            var bt = new BridgeTalk();
            bt.target = targets[i];
            bt.body = code;
            bt.onError = function(e){{ try{{ $.writeln("BT error: "+e.body);}}catch(_){{ }} alert("BridgeTalk ошибка: " + e.body); }};
            sent = bt.send(10000);
            if (sent){{ alert("Скрипт отправлен в " + targets[i] + ". Проверь Premiere."); }}
        }}catch(ex){{}}
    }}
    if (!sent){{ alert("Не удалось отправить скрипт в Premiere. Убедитесь, что Premiere запущен."); }}
}})();
"""
        
        # Сохраняем BridgeTalk скрипт
        bridgetalk_path = "run_auto_highlight.jsx";
        with open(bridgetalk_path, "w", encoding="utf-8") as f:
            f.write(bridgetalk_script);
        
        self.log(f"BridgeTalk скрипт создан: {bridgetalk_path}");
        self.log(f"JSX файл: {jsx_absolute_path}");
        messagebox.showinfo("BridgeTalk скрипт", f"Создан: {bridgetalk_path}\n\nЗапустите его в ExtendScript Toolkit!");
        
        return bridgetalk_path;
    
    def run_bridgetalk_script(self):
        """Запускает BridgeTalk скрипт в ExtendScript Toolkit"""
        bridgetalk_path = "run_auto_highlight.jsx";
        if not os.path.exists(bridgetalk_path):
            messagebox.showerror("Ошибка", "Сначала создайте BridgeTalk скрипт");
            return;
        
        # Пути к ExtendScript Toolkit
        extendscript_paths = [
            r"C:\Program Files (x86)\Adobe\Adobe ExtendScript Toolkit CC\ExtendScript Toolkit.exe",
            r"C:\Program Files\Adobe\Adobe ExtendScript Toolkit CC\ExtendScript Toolkit.exe",
            r"C:\Program Files (x86)\Adobe\ExtendScript Toolkit CC\ExtendScript Toolkit.exe",
        ];
        
        toolkit_found = False;
        for path in extendscript_paths:
            if os.path.exists(path):
                try:
                    # Запускаем ExtendScript Toolkit с BridgeTalk скриптом
                    subprocess.Popen([path, bridgetalk_path]);
                    toolkit_found = True;
                    self.log(f"Запущен ExtendScript Toolkit с BridgeTalk скриптом: {path}");
                    self.log("");
                    self.log("🚀 Инструкция:");
                    self.log("1. В ExtendScript Toolkit нажмите 'Run' (▶️) или F5");
                    self.log("2. BridgeTalk автоматически отправит скрипт в Premiere Pro");
                    self.log("3. Убедитесь, что Premiere Pro ЗАПУЩЕН");
                    self.log("4. Проверьте результат в Premiere Pro");
                    break;
                except Exception as e:
                    self.log(f"Ошибка запуска ExtendScript Toolkit: {e}");
        
        if not toolkit_found:
            self.log("ExtendScript Toolkit не найден!");
            messagebox.showerror("Ошибка", 
                "ExtendScript Toolkit не найден!\n\n"
                "Установите Adobe ExtendScript Toolkit CC или\n"
                "запустите скрипт вручную в ExtendScript Toolkit");
    
    def run(self):
        self.root.mainloop()

if __name__ == "__main__":
    app = PremiereAutomationGUI();
    app.run();
