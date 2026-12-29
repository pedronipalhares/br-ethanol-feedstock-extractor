"""
Extractor for Brazilian ethanol feedstock data from ANP

This module extracts monthly ethanol feedstock data from ANP website.
It includes data for different feedstocks like sugarcane, corn, bagasse, and others.
"""

import pandas as pd
import requests as rq
import ssl
import urllib3
import warnings
import logging
import zipfile
import io
import unicodedata
from pathlib import Path
import os
import sys
from urllib3.util.ssl_ import create_urllib3_context

# Add the parent directory to the Python path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from import_utils import ensure_datasets_dir, save_dataset

# Offline compatibility
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from offline_io import track_run, record_series  # noqa: E402
OFFLINE_ENABLED = True

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Disable SSL warnings
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.simplefilter(action='ignore', category=FutureWarning)
warnings.filterwarnings("ignore")

def normalize_text(text: str) -> str:
    """
    Normalize text by removing special characters and converting to proper encoding
    
    Args:
        text: Text to normalize
        
    Returns:
        Normalized text
    """
    try:
        # Convert to string if not already
        text = str(text)
        # Normalize unicode characters
        text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
        return text
    except Exception:
        return text

class TLSAdapter(rq.adapters.HTTPAdapter):
    """Custom adapter to handle TLS connections with specific SSL context."""
    
    def init_poolmanager(self, *args, **kwargs):
        ctx = create_urllib3_context()
        ctx.check_hostname=True
        ctx.verify_mode = ssl.CERT_REQUIRED
        kwargs['ssl_context'] = ctx
        return super(TLSAdapter, self).init_poolmanager(*args, **kwargs)

class BrazilEthanolFeedstockExtractor:
    """Extractor for Brazilian ethanol data from ANP"""
    
    def __init__(self):
        """Initialize the extractor"""
        self.filenames = {
            'feedstock': 'BR_ETHANOL_FEEDSTOCK.csv',
            'production': 'BR_ETHANOL_FEEDSTOCK_PRODUCTION.csv'
        }
        self.url = 'https://www.gov.br/anp/pt-br/assuntos/producao-e-fornecimento-de-biocombustiveis/etanol/arquivos-etanol/pb-da-etanol.zip'
        self.session = self._setup_session()
        
        # Region name mappings
        self.region_mappings = {
            normalize_text('NORDESTE'): 'Northeast',
            normalize_text('SUL'): 'South',
            normalize_text('SUDESTE'): 'Southeast',
            normalize_text('CENTRO OESTE'): 'Mid-West',
            normalize_text('NORTE'): 'North'
        }
        
        # Product name mappings
        self.product_mappings = {
            normalize_text('BAGAÇO OU PALHA DE CANA'): 'Bagasse',
            normalize_text('CANA DE AÇÚCAR'): 'Sugarcane',
            normalize_text('MELAÇO'): 'Melasse',
            normalize_text('MILHO'): 'Corn',
            normalize_text('OUTRAS MATÉRIAS - PRIMAS'): 'Other'
        }
        
        # State name mappings with proper accents
        self.state_mappings = {
            'ALAGOAS': 'Alagoas',
            'AMAZONAS': 'Amazonas',
            'BAHIA': 'Bahia',
            'CEARA': 'Ceará',
            'ESPIRITO SANTO': 'Espírito Santo',
            'GOIAS': 'Goiás',
            'MARANHAO': 'Maranhão',
            'MATO GROSSO': 'Mato Grosso',
            'MATO GROSSO DO SUL': 'Mato Grosso do Sul',
            'MINAS GERAIS': 'Minas Gerais',
            'PARA': 'Pará',
            'PARAIBA': 'Paraíba',
            'PARANA': 'Paraná',
            'PERNAMBUCO': 'Pernambuco',
            'PIAUI': 'Piauí',
            'RIO DE JANEIRO': 'Rio de Janeiro',
            'RIO GRANDE DO NORTE': 'Rio Grande do Norte',
            'RIO GRANDE DO SUL': 'Rio Grande do Sul',
            'RONDONIA': 'Rondônia',
            'SAO PAULO': 'São Paulo',
            'SERGIPE': 'Sergipe',
            'TOCANTINS': 'Tocantins'
        }
    
    def _setup_session(self) -> rq.Session:
        """Set up a requests session with custom TLS adapter"""
        session = rq.Session()
        session.mount('https://', TLSAdapter())
        return session
    
    def _fetch_data(self) -> dict:
        """Fetch data from ANP website and extract all CSV files"""
        try:
            logger.info("Fetching ethanol data from ANP")
            
            # Download the zip file
            response = self.session.get(self.url, verify=True)
            response.raise_for_status()
            
            # Create a BytesIO object from the response content
            zip_buffer = io.BytesIO(response.content)
            
            # Dictionary to store dataframes
            dataframes = {}
            
            # Extract all CSV files from the zip
            with zipfile.ZipFile(zip_buffer) as zip_ref:
                logger.info(f"Files in zip: {zip_ref.namelist()}")
                
                # File structure in ANP zip:
                # - "MatériaPrima" contains FEEDSTOCK data (Produto, Quantidade Processada)
                # - "Produção" contains PRODUCTION data (Produção Etanol Hidratado/Anidro)
                
                # Process MatériaPrima file (feedstock data)
                feedstock_file = next((name for name in zip_ref.namelist() if 'MatériaPrima' in name or 'Materia' in name), None)
                if feedstock_file:
                    logger.info(f"Processing feedstock file: {feedstock_file}")
                    dataframes['feedstock'] = self._read_csv_from_zip(zip_ref, feedstock_file)
                
                # Process Produção file (production data)
                production_file = next((name for name in zip_ref.namelist() if 'Produção' in name or 'Producao' in name or 'Produ' in name), None)
                if production_file:
                    logger.info(f"Processing production file: {production_file}")
                    dataframes['production'] = self._read_csv_from_zip(zip_ref, production_file)
                
            logger.info(f"Successfully fetched {len(dataframes)} datasets")
            return dataframes
            
        except Exception as e:
            logger.error(f"Error fetching data: {str(e)}")
            raise
    
    def _read_csv_from_zip(self, zip_ref, csv_filename: str) -> pd.DataFrame:
        """Read a CSV file from zip with multiple encoding attempts"""
        try:
            # Try different encodings
            with zip_ref.open(csv_filename) as csv_file:
                try:
                    return pd.read_csv(csv_file, thousands=',', encoding='utf-8')
                except UnicodeDecodeError:
                    pass
            
            # Try latin1
            with zip_ref.open(csv_filename) as csv_file:
                try:
                    return pd.read_csv(csv_file, thousands=',', encoding='latin1')
                except UnicodeDecodeError:
                    pass
            
            # Try cp1252
            with zip_ref.open(csv_filename) as csv_file:
                return pd.read_csv(csv_file, thousands=',', encoding='cp1252')
                
        except Exception as e:
            logger.error(f"Error reading {csv_filename}: {str(e)}")
            raise
    
    def _process_feedstock_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Process the ethanol feedstock data (from MatériaPrima file)"""
        try:
            # Log actual columns from the downloaded file
            logger.info(f"Feedstock file actual columns: {list(df.columns)}")
            logger.info(f"Feedstock file shape: {df.shape}")
            if not df.empty:
                logger.info(f"First few rows:\n{df.head()}")
            
            # Actual columns: Mês/Ano, Região, Estado, Produto, Quantidade Processada (t)
            # Verify we have the expected number of columns
            if len(df.columns) != 5:
                logger.warning(f"Expected 5 columns but found {len(df.columns)}: {list(df.columns)}")
            
            df.columns = ['Date', 'Region', 'State', 'Product', 'Volume_Processed_Tons']
            
            # Convert Date to datetime (format: MM/YYYY)
            df['Date'] = pd.to_datetime(df['Date'], format='%m/%Y')
            
            # Add Year and Month columns
            df['Year'] = df['Date'].dt.year
            df['Month'] = df['Date'].dt.month
            
            # Normalize text before mapping
            df['Region'] = df['Region'].apply(normalize_text)
            df['Product'] = df['Product'].apply(normalize_text)
            df['State'] = df['State'].apply(normalize_text)
            
            # Map region names to English
            df['Region'] = df['Region'].replace(self.region_mappings)
            
            # Map state names with proper encoding
            df['State'] = df['State'].replace(self.state_mappings)
            
            # Map product names to English
            df['Product'] = df['Product'].replace(self.product_mappings)
            
            # Convert volume column to numeric, handling any non-numeric values
            df['Volume_Processed_Tons'] = pd.to_numeric(df['Volume_Processed_Tons'], errors='coerce').fillna(0)
            
            # Calculate volume in million tons (keep both original and converted)
            df['Volume_Processed_Tons_mn'] = df['Volume_Processed_Tons'] / 1e6
            
            # Reorder columns: Date, Year, Month, Region, State, Product, Volume columns
            df = df[['Date', 'Year', 'Month', 'Region', 'State', 'Product', 
                     'Volume_Processed_Tons', 'Volume_Processed_Tons_mn']]
            
            # Sort by date and region
            df = df.sort_values(['Date', 'Region', 'State', 'Product'])
            
            # Reset index
            df = df.reset_index(drop=True)
            
            logger.info(f"Successfully processed feedstock data with {len(df)} records")
            return df
            
        except Exception as e:
            logger.error(f"Error processing feedstock data: {str(e)}")
            raise
    
    def _process_production_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Process the ethanol production data (from Produção file)"""
        try:
            # Log actual columns from the downloaded file
            logger.info(f"Production file actual columns: {list(df.columns)}")
            logger.info(f"Production file shape: {df.shape}")
            if not df.empty:
                logger.info(f"First few rows:\n{df.head()}")
            
            # Actual columns: Mês/Ano, Região, Estado, Produção Etanol Hidratado(m³), Produção Etanol Anidro (m³)
            # Verify we have the expected number of columns
            if len(df.columns) != 5:
                logger.warning(f"Expected 5 columns but found {len(df.columns)}: {list(df.columns)}")
            
            df.columns = ['Date', 'Region', 'State', 'Production_Hydrated_m3', 'Production_Anhydrous_m3']
            
            # Convert Date to datetime (format: MM/YYYY)
            df['Date'] = pd.to_datetime(df['Date'], format='%m/%Y')
            
            # Add Year and Month columns
            df['Year'] = df['Date'].dt.year
            df['Month'] = df['Date'].dt.month
            
            # Normalize text before mapping
            df['Region'] = df['Region'].apply(normalize_text)
            df['State'] = df['State'].apply(normalize_text)
            
            # Map region names to English
            df['Region'] = df['Region'].replace(self.region_mappings)
            
            # Map state names with proper encoding
            df['State'] = df['State'].replace(self.state_mappings)
            
            # Convert production columns to numeric, handling any non-numeric values
            df['Production_Hydrated_m3'] = pd.to_numeric(df['Production_Hydrated_m3'], errors='coerce').fillna(0)
            df['Production_Anhydrous_m3'] = pd.to_numeric(df['Production_Anhydrous_m3'], errors='coerce').fillna(0)
            
            # Calculate volumes in million cubic meters (keep both original and converted)
            df['Production_Hydrated_m3_mn'] = df['Production_Hydrated_m3'] / 1e6
            df['Production_Anhydrous_m3_mn'] = df['Production_Anhydrous_m3'] / 1e6
            
            # Calculate total production (both original and converted)
            df['Production_Total_m3'] = df['Production_Hydrated_m3'] + df['Production_Anhydrous_m3']
            df['Production_Total_m3_mn'] = df['Production_Hydrated_m3_mn'] + df['Production_Anhydrous_m3_mn']
            
            # Reorder columns: Date, Year, Month, Region, State, Production columns
            df = df[['Date', 'Year', 'Month', 'Region', 'State',
                     'Production_Hydrated_m3', 'Production_Hydrated_m3_mn',
                     'Production_Anhydrous_m3', 'Production_Anhydrous_m3_mn',
                     'Production_Total_m3', 'Production_Total_m3_mn']]
            
            # Sort by date and region
            df = df.sort_values(['Date', 'Region', 'State'])
            
            # Reset index
            df = df.reset_index(drop=True)
            
            logger.info(f"Successfully processed production data with {len(df)} records")
            return df
            
        except Exception as e:
            logger.error(f"Error processing production data: {str(e)}")
            raise
    
    def _save_data(self, dataframes: dict) -> None:
        """Save the processed data to CSV files"""
        try:
            # Get the datasets directory
            datasets_dir = ensure_datasets_dir()
            
            # Save each dataset
            for data_type, df in dataframes.items():
                if df is None or df.empty:
                    logger.warning(f"No {data_type} data to save")
                    continue
                
                filename = self.filenames.get(data_type)
                if not filename:
                    logger.warning(f"No filename defined for {data_type}")
                    continue
                
                # Save data with UTF-8 encoding
                file_path = datasets_dir / filename
                save_dataset(df, file_path, index=False, encoding='utf-8-sig')
                logger.info(f"Saved Brazilian ethanol {data_type} data to {file_path} ({len(df)} records)")
            
        except Exception as e:
            logger.error(f"Error saving data: {str(e)}")
    
    def extract(self) -> dict:
        """Main method to extract and process all ethanol data"""
        try:
            logger.info("Starting Brazilian ethanol data extraction")
            
            # Fetch all data from zip
            raw_dataframes = self._fetch_data()
            
            # Process each dataset
            processed_dataframes = {}
            
            if 'feedstock' in raw_dataframes:
                logger.info("Processing feedstock data...")
                processed_dataframes['feedstock'] = self._process_feedstock_data(raw_dataframes['feedstock'])
            
            if 'production' in raw_dataframes:
                logger.info("Processing production data...")
                processed_dataframes['production'] = self._process_production_data(raw_dataframes['production'])
            
            # Save all datasets
            self._save_data(processed_dataframes)
            
            # Log summary
            for data_type, df in processed_dataframes.items():
                if df is not None and not df.empty:
                    logger.info(f"Successfully extracted {data_type} data up to {df.Date.max()}")
            
            return processed_dataframes
            
        except Exception as e:
            logger.error(f"Failed to extract Brazilian ethanol data: {str(e)}")
            raise

def run():
    """Entry point with Offline compatibility wrapper."""
    with track_run("br_ethanol_feedstock") as stats:
        extractor = BrazilEthanolFeedstockExtractor()
        dataframes = extractor.extract()

        # Feedstock (volume processed by region/state/product)
        feedstock = dataframes.get("feedstock")
        if feedstock is not None and not feedstock.empty:
            f_db = feedstock.assign(
                date=pd.to_datetime(feedstock["Date"]).dt.date,
                value=feedstock["Volume_Processed_Tons"].astype(float),
                dims=feedstock.apply(
                    lambda r: {
                        "region": str(r["Region"]),
                        "state": str(r["State"]),
                        "product": str(r["Product"]),
                    },
                    axis=1,
                ),
            )[["date", "value", "dims"]].dropna(subset=["value"])
            r = record_series(f_db, series_id="BR_ETHANOL_FEEDSTOCK", run_id=stats["run_id"])
            stats["rows_written"] += r.rows_written
            stats["rows_added"]   += r.rows_added
            stats["rows_revised"] += r.rows_revised
            logger.info(f"BR_ETHANOL_FEEDSTOCK offline wrote {r.rows_written}")

        # Feedstock production (hydrated + anhydrous by region/state, melted)
        production = dataframes.get("production")
        if production is not None and not production.empty:
            long = production.melt(
                id_vars=["Date", "Region", "State"],
                value_vars=["Production_Hydrated_m3", "Production_Anhydrous_m3"],
                var_name="metric",
                value_name="value",
            ).dropna(subset=["value"])
            long["dims"] = long.apply(
                lambda r: {
                    "region": str(r["Region"]),
                    "state": str(r["State"]),
                    "metric": str(r["metric"]),
                },
                axis=1,
            )
            long = long.rename(columns={"Date": "date"})[["date", "value", "dims"]]
            long["date"] = pd.to_datetime(long["date"]).dt.date
            r = record_series(long, series_id="BR_ETHANOL_FEEDSTOCK_PRODUCTION", run_id=stats["run_id"])
            stats["rows_written"] += r.rows_written
            stats["rows_added"]   += r.rows_added
            stats["rows_revised"] += r.rows_revised
            logger.info(f"BR_ETHANOL_FEEDSTOCK_PRODUCTION offline wrote {r.rows_written}")

        return dataframes


def main():
    """Backwards-compatible alias for run()."""
    return run()


if __name__ == "__main__":
    run()
